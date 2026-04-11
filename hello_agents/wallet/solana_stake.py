"""Solana 原生质押账户：getProgramAccounts(Stake) + getStakeActivation。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from .balance_types import PortfolioPosition

STAKE_PROGRAM_ID = "Stake1111111111111111111111111111111111111211"


def _lamports_to_sol_str(lamports: int) -> str:
    if lamports <= 0:
        return "0"
    return f"{lamports / 1e9:.9f}".rstrip("0").rstrip(".")


def _fmt_usd(v: float) -> str:
    if v >= 1000:
        return f"{v:,.2f}"
    return f"{v:.2f}"


def _delegated_lamports_from_parsed(parsed: Dict[str, Any]) -> int:
    if not isinstance(parsed, dict):
        return 0
    typ = parsed.get("type")
    info = parsed.get("info") or {}
    if typ != "delegated":
        return 0
    stake = info.get("stake") or {}
    deleg = stake.get("delegation") or {}
    s = deleg.get("stake")
    if s is None:
        return 0
    try:
        return int(s)
    except (TypeError, ValueError):
        return 0


def _status_display(state: str) -> str:
    s = (state or "").lower()
    if s == "active":
        return "Active"
    if s == "inactive":
        return "Inactive"
    if s == "activating":
        return "Activating"
    if s == "deactivating":
        return "Deactivating"
    return state or "—"


def fetch_native_stake_positions(
    rpc_call: Callable[..., Any],
    owner_address: str,
    wsol_usd: Optional[float],
    enable_usd: bool,
) -> List[PortfolioPosition]:
    """
    查询 owner 作为 authorized.staker 或 authorized.withdrawer 的质押账户。
    需 RPC 支持 getProgramAccounts（部分公共节点会拒绝或返回错误）。
    """
    seen: set[str] = set()
    items: List[Dict[str, Any]] = []
    for offset in (12, 44):
        try:
            res = rpc_call(
                "getProgramAccounts",
                [
                    STAKE_PROGRAM_ID,
                    {
                        "encoding": "jsonParsed",
                        "filters": [
                            {"memcmp": {"offset": offset, "bytes": owner_address}},
                        ],
                    },
                ],
            )
        except Exception:
            continue
        for row in res or []:
            if not isinstance(row, dict):
                continue
            pk = row.get("pubkey")
            if not pk or pk in seen:
                continue
            seen.add(pk)
            items.append(row)

    out: List[PortfolioPosition] = []
    for row in items:
        pk = row.get("pubkey") or ""
        acc = row.get("account") or {}
        data = acc.get("data")
        if not isinstance(data, dict):
            continue
        parsed = data.get("parsed")
        if not isinstance(parsed, dict):
            continue
        lamports = _delegated_lamports_from_parsed(parsed)
        if lamports <= 0:
            continue
        state = ""
        try:
            act = rpc_call("getStakeActivation", [pk])
            if isinstance(act, dict):
                state = str(act.get("state") or "")
        except Exception:
            pass
        usd_e: Optional[str] = None
        if enable_usd and wsol_usd is not None:
            try:
                usd_e = _fmt_usd((lamports / 1e9) * wsol_usd)
            except Exception:
                pass
        out.append(
            PortfolioPosition(
                kind="staking",
                title="SOL",
                subtitle="Solana · 质押",
                amount_raw=str(lamports),
                amount_human=_lamports_to_sol_str(lamports),
                decimals=9,
                usd_estimate=usd_e,
                apy_percent=None,
                status=_status_display(state),
            )
        )

    out.sort(key=lambda p: -int(p.amount_raw))
    return out
