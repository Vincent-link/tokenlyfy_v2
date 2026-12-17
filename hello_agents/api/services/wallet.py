"""Noa wallet responsibilities."""

from __future__ import annotations
import asyncio
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional
import httpx
from hello_agents.infrastructure.http_client import http_post
import hello_agents.api.diagnostics as diagnostics_module
from hello_agents.api.i18n import t
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
import hello_agents.wallet as wallet_module
import hello_agents.wallet.portfolio_serializers as wallet_portfolio_serializers_module

logger = logging.getLogger(__name__)


def _atomic_amount_text(raw: Any, decimals: Any) -> str:
    try:
        scale = max(0, min(int(decimals), 18))
        value = Decimal(str(raw)) / (Decimal(10) ** scale)
    except (InvalidOperation, TypeError, ValueError):
        return str(raw or "")
    return format(value, "f").rstrip("0").rstrip(".") or "0"


def _derive_user_id_from_connections(
    connections: List[wallet_module.Connection],
) -> str:
    """按产品规格从主连接（connections[0]）推导稳定 Solana user_id：addr_sol_ + base58 公钥。"""
    if not connections:
        raise ValueError("connections must not be empty")
    c = connections[0]
    addr = c.address.strip()
    if not addr:
        raise ValueError("empty address")
    if c.chain_id != wallet_module.ChainId.SOLANA:
        raise ValueError(t("error.solana_wallet_only"))
    return f"addr_sol_{addr}"


def _resolve_user_id(body: Dict[str, Any], headers: Any) -> str:
    """已弃用：受保护接口应使用 require_auth_user。仅 health 等保留。"""
    uid = body.get("user_id") if isinstance(body, dict) else None
    if uid:
        return str(uid).strip()
    if hasattr(headers, "get"):
        uid = headers.get("x-user-id") or headers.get("x-session-id")
        if uid:
            return str(uid).strip()
    return "anon_" + uuid.uuid4().hex[:12]


def _connections_from_body(body: Dict[str, Any]) -> List[wallet_module.Connection]:
    """从 body.connections 构建 Connection 列表，无效项跳过"""
    raw = body.get("connections") if isinstance(body, dict) else []
    if not isinstance(raw, list):
        return []
    conns: List[wallet_module.Connection] = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        chain_id = wallet_module.parse_chain_id(str(c.get("chain_id", "")).strip())
        address = str(c.get("address", "")).strip()
        if chain_id and address:
            conns.append(wallet_module.Connection(chain_id=chain_id, address=address))
    return conns


def _connections_from_profile_rows(
    rows: List[Dict[str, Any]],
) -> List[wallet_module.Connection]:
    """从 profile.wallet_connections 构建 Connection 列表"""
    conns: List[wallet_module.Connection] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        chain_id = wallet_module.parse_chain_id(str(row.get("chain_id", "")).strip())
        address = str(row.get("address", "")).strip()
        if chain_id and address:
            conns.append(wallet_module.Connection(chain_id=chain_id, address=address))
    return conns


def _positions_snapshot_from_agg(agg: Any) -> Dict[str, List[Dict[str, Any]]]:
    """ChainBalance.positions -> 可 JSON 序列化的 dict 列表（按链 key）。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for k, bal in agg.by_chain.items():
        pos = getattr(bal, "positions", None) or []
        if pos:
            out[k] = [p.model_dump() for p in pos]
    return out


def _tokens_snapshot_from_agg(agg: Any) -> Dict[str, List[Dict[str, Any]]]:
    """ChainBalance -> 前端代币行（含 logo、名称）。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for k, bal in agg.by_chain.items():
        out[k] = wallet_portfolio_serializers_module.serialize_portfolio_token_rows(bal)
    return out


def _solana_rpc(method: str, params: List[Any]) -> Any:
    """Read Solana RPC data used by wallet activity enrichment."""
    rpc_url = os.getenv("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"
    try:
        retries = max(0, min(int(os.getenv("SOLANA_RPC_RETRIES", "2")), 4))
    except ValueError:
        retries = 2
    attempts = retries + 1
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            resp = http_post(
                rpc_url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                timeout=20,
            )
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt + 1 < attempts:
                time.sleep(0.25 * (2**attempt))
                continue
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise RuntimeError("Invalid Solana RPC JSON payload")
            if data.get("error"):
                raise RuntimeError(json.dumps(data["error"], ensure_ascii=False))
            return data.get("result")
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(0.25 * (2**attempt))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("Solana RPC request failed")


def _annotate_activity_sources(
    activities: List[Dict[str, Any]],
    *,
    user_id: str,
    wallet_address: str,
    storage: Any,
    trade_intents: Any,
) -> None:
    signatures = [str(row.get("signature") or "") for row in activities]
    attributions = storage.get_trade_attributions(user_id, signatures)
    for row in activities:
        signature = str(row.get("signature") or "")
        attribution = attributions.get(signature)
        if not attribution and row.get("status") == "Success":
            verified = trade_intents.get_confirmed_by_signature(signature, user_id)
            if verified:
                storage.record_trade_attribution(
                    signature=signature,
                    user_id=user_id,
                    wallet_address=str(
                        verified.get("wallet_address") or wallet_address
                    ),
                    source="noa_assisted",
                    request_id=str(verified.get("request_id") or "") or None,
                    input_mint=str(verified.get("input_mint") or "") or None,
                    output_mint=str(verified.get("output_mint") or "") or None,
                    input_amount=str(verified.get("amount") or "") or None,
                )
                attribution = {"source": "noa_assisted"}
        if attribution:
            row["source"] = "noa_assisted"
            row["source_label"] = t("activity.source.noa_assisted")
            continue
        deltas = row.get("asset_deltas") or []
        has_spend = any(float(delta.get("amount") or 0) < 0 for delta in deltas)
        has_receive = any(float(delta.get("amount") or 0) > 0 for delta in deltas)
        if has_receive and not has_spend and row.get("type") != "Swap":
            row["source"] = "imported"
            row["source_label"] = t("activity.source.imported")
        else:
            row["source"] = "external"
            row["source_label"] = t("activity.source.external")


def _portfolio_token_rows(profile: Any) -> List[Dict[str, Any]]:
    rows_out: List[Dict[str, Any]] = []
    token_snapshot = getattr(profile, "wallet_tokens_snapshot", None) or {}
    for rows in token_snapshot.values():
        if isinstance(rows, list):
            rows_out.extend(row for row in rows if isinstance(row, dict))
    return rows_out


def _sync_wallet_snapshot_if_empty(profile_store: Any, user_id: str) -> None:
    """
    若画像已有 wallet_connections 但 wallet_balance_snapshot 为空，则拉链更新快照。
    避免对话时仅有连接无余额摘要、模型被迫向用户索要 JSON。
    """
    prof = profile_store.get(user_id)
    if not prof or not (prof.wallet_connections or []):
        return
    snap = prof.wallet_balance_snapshot
    if snap:
        return
    conns = _connections_from_profile_rows(list(prof.wallet_connections))
    if not conns:
        return
    try:
        registry = wallet_module.create_default_registry()
        agg = registry.fetch_all_chains(conns)
    except Exception:
        return
    if not agg.by_chain and agg.errors:
        return
    snapshot: Dict[str, str] = {}
    for k, bal in agg.by_chain.items():
        snapshot[k] = bal.to_summary()
    pos_snap = _positions_snapshot_from_agg(agg)
    tok_snap = _tokens_snapshot_from_agg(agg)
    now = datetime.now(timezone.utc).isoformat()
    profile_store.update(
        user_id,
        wallet_balance_snapshot=snapshot,
        wallet_positions_snapshot=pos_snap,
        wallet_tokens_snapshot=tok_snap,
        wallet_synced_at=now,
    )


def _fresh_chat_wallet_assets(profile: Any) -> Optional[List[Dict[str, str]]]:
    """Read balances and precision for ALL/percentages, without a cache fallback."""
    conns = [
        conn
        for conn in _connections_from_profile_rows(
            list(getattr(profile, "wallet_connections", None) or [])
        )
        if conn.chain_id == wallet_module.ChainId.SOLANA
    ]
    if len(conns) != 1:
        return None
    try:
        agg = wallet_module.create_default_registry().fetch_all_chains(conns)
        expected = {f"{conn.chain_id.value}:{conn.address}" for conn in conns}
        if agg.errors or not expected.issubset(agg.by_chain):
            return None
        return trading_chat_ui_module.asset_refs_from_wallet_snapshot(
            _tokens_snapshot_from_agg(agg)
        )
    except Exception:
        return None


async def _chat_mint_metadata(service: Any, mint: str) -> Optional[Dict[str, str]]:
    """Use the existing exact-mint metadata service, without quoting or ordering."""
    try:
        token = await asyncio.wait_for(service.token(mint), timeout=8)
        if token.mint == mint:
            return {"symbol": token.symbol, "mint": token.mint}
    except Exception:
        pass
    return None


def _sync_wallet_profile(
    profile_store: Any,
    user_id: str,
    connections: List[wallet_module.Connection],
) -> None:
    """Refresh chain data after login without delaying session issuance."""
    try:
        registry = wallet_module.create_default_registry()
        agg = registry.fetch_all_chains(connections)
    except Exception as exc:
        diagnostics_module._log_safe_failure("wallet_background_sync_failed", exc)
        return
    if not agg.by_chain and agg.errors:
        logger.info("wallet_background_sync_kept_last_snapshot")
        return
    snapshot = {key: balance.to_summary() for key, balance in agg.by_chain.items()}
    profile_store.update(
        user_id,
        wallet_balance_snapshot=snapshot,
        wallet_positions_snapshot=_positions_snapshot_from_agg(agg),
        wallet_tokens_snapshot=_tokens_snapshot_from_agg(agg),
        wallet_synced_at=datetime.now(timezone.utc).isoformat(),
    )
