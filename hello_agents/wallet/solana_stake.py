"""Solana 原生质押账户：getProgramAccounts(Stake) + getStakeActivation。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from .balance_types import PortfolioPosition

# Canonical 32-byte Solana Stake Program public key.
STAKE_PROGRAM_ID = "Stake11111111111111111111111111111111111111"
U64_MAX = 18_446_744_073_709_551_615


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


def _authorities_from_parsed(parsed: Dict[str, Any]) -> tuple[str, str]:
    info = parsed.get("info") or {}
    meta = info.get("meta") or {}
    authorized = meta.get("authorized") or {}
    return (
        str(authorized.get("staker") or ""),
        str(authorized.get("withdrawer") or ""),
    )


def _epoch_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _status_from_delegation_epochs(
    parsed: Dict[str, Any], current_epoch: Optional[int]
) -> str:
    if current_epoch is None:
        return ""
    info = parsed.get("info") or {}
    stake = info.get("stake") or {}
    delegation = stake.get("delegation") or {}
    activation_epoch = _epoch_int(delegation.get("activationEpoch"))
    deactivation_epoch = _epoch_int(delegation.get("deactivationEpoch"))
    if deactivation_epoch is not None and deactivation_epoch != U64_MAX:
        return "deactivating" if current_epoch <= deactivation_epoch else "inactive"
    if activation_epoch is not None and current_epoch <= activation_epoch:
        return "activating"
    return "active"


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
    current_epoch: Optional[int] = None
    epoch_loaded = False
    stake_activation_unsupported = False
    for row in items:
        pk = row.get("pubkey") or ""
        acc = row.get("account") or {}
        data = acc.get("data")
        if not isinstance(data, dict):
            continue
        parsed = data.get("parsed")
        if not isinstance(parsed, dict):
            continue
        delegated_lamports = _delegated_lamports_from_parsed(parsed)
        try:
            account_lamports = int(acc.get("lamports") or 0)
        except (TypeError, ValueError):
            account_lamports = 0
        parsed_type = str(parsed.get("type") or "").lower()
        # Deactivated accounts can retain their old delegation record. Value
        # the complete account (including rent), not that stale stake field.
        lamports = account_lamports
        if lamports <= 0 or parsed_type not in {"delegated", "initialized"}:
            continue
        state = "inactive" if parsed_type == "initialized" else ""
        estimated = False
        if parsed_type == "delegated":
            act = None
            if not stake_activation_unsupported:
                try:
                    act = rpc_call("getStakeActivation", [pk])
                except Exception as exc:
                    err_text = str(exc).lower()
                    if any(
                        tok in err_text
                        for tok in (
                            "method not found",
                            "-32601",
                            "not supported",
                            "unsupported",
                            "disabled",
                        )
                    ):
                        stake_activation_unsupported = True
                    act = None
            if isinstance(act, dict):
                state = str(act.get("state") or "")
            else:
                estimated = True
                if not epoch_loaded:
                    epoch_loaded = True
                    try:
                        epoch_info = rpc_call("getEpochInfo", [{"commitment": "confirmed"}])
                        if isinstance(epoch_info, dict):
                            current_epoch = _epoch_int(epoch_info.get("epoch"))
                    except Exception:
                        current_epoch = None
                state = _status_from_delegation_epochs(parsed, current_epoch)
        staker_authority, withdrawer_authority = _authorities_from_parsed(parsed)
        usd_e: Optional[str] = None
        if enable_usd and wsol_usd is not None:
            try:
                usd_e = _fmt_usd((lamports / 1e9) * wsol_usd)
            except Exception:
                pass
        out.append(
            PortfolioPosition(
                kind="staking",
                account_address=pk,
                title="SOL",
                subtitle="Solana · 质押",
                amount_raw=str(lamports),
                amount_human=_lamports_to_sol_str(lamports),
                decimals=9,
                usd_estimate=usd_e,
                apy_percent=None,
                status=_status_display(state),
                account_balance_raw=str(account_lamports),
                delegated_amount_raw=str(delegated_lamports),
                rent_reserve_raw=str((parsed.get("info", {}).get("meta") or {}).get("rentExemptReserve") or "0"),
                status_is_estimated=estimated,
                staker_authority=staker_authority,
                withdrawer_authority=withdrawer_authority,
                can_deactivate=bool(staker_authority and staker_authority == owner_address),
                can_withdraw=bool(withdrawer_authority and withdrawer_authority == owner_address),
            )
        )

    out.sort(key=lambda p: -int(p.amount_raw))
    return out
