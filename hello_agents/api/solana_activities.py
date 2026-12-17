"""Solana 近期活动：getSignaturesForAddress + 轻量交易分类。"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import os
import threading
from time import monotonic
from typing import Any, Callable, Dict, List, Optional

from hello_agents.solana_trading.constants import (
    JUP_MINT,
    SOL_MINT,
    USDC_MINT,
    USDT_MINT,
)
from hello_agents.wallet.solana_known_mints import KNOWN_SOLANA_SYMBOLS

# Jupiter 聚合器常见 program id（用于把活动标成 Swap）
_JUPITER_PROGRAMS = {
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
    "JUP4Fb2cqiRUcaTHdrPC8h2gNsA2ETXiPDD33WcGuJB",
    "JUP5cHjnnCx2DppVsufsLrXs8EBUsFLpEcafyXZIUKb",
    "jupiterSwapAgqWapWQbSQCbysmePcxg4Ja2jGpdWq",
}
_SYSTEM_PROGRAM = "11111111111111111111111111111111"
_TOKEN_SYMBOLS = {
    **KNOWN_SOLANA_SYMBOLS,
    SOL_MINT: "SOL",
    USDC_MINT: "USDC",
    USDT_MINT: "USDT",
    JUP_MINT: "JUP",
}


def _iso_from_block_time(block_time: Any) -> Optional[str]:
    try:
        ts = int(block_time)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _account_keys_from_tx(tx: Dict[str, Any]) -> List[str]:
    message = ((tx.get("transaction") or {}).get("message") or {})
    keys = message.get("accountKeys") or []
    out: List[str] = []
    for k in keys:
        if isinstance(k, str):
            out.append(k)
        elif isinstance(k, dict):
            pubkey = k.get("pubkey")
            out.append(pubkey if isinstance(pubkey, str) else "")
        else:
            # Balance arrays use message account indexes. Do not shift a later
            # wallet into the fee-payer slot if an earlier key is unavailable.
            out.append("")
    return out


def _fee_evidence(tx: Dict[str, Any], address: str) -> tuple[Optional[int], Optional[str], Optional[int]]:
    """Return transaction fee, payer and this wallet's fee, preserving unknowns."""
    meta = tx.get("meta")
    raw_fee = meta.get("fee") if isinstance(meta, dict) else None
    fee = raw_fee if type(raw_fee) is int and 0 <= raw_fee <= 2**64 - 1 else None
    keys = _account_keys_from_tx(tx)
    payer = keys[0].strip() or None if keys else None
    wallet_fee = None if fee is None or payer is None else fee if payer == address else 0
    return fee, payer, wallet_fee


def _classify_activity(tx: Optional[Dict[str, Any]], has_err: bool) -> str:
    if has_err:
        return "Failed"
    if not tx:
        return "Transaction"
    keys = set(_account_keys_from_tx(tx))
    if keys & _JUPITER_PROGRAMS:
        return "Swap"
    # 简单转账：仅含 system program、无 Jupiter
    if _SYSTEM_PROGRAM in keys and len(keys) <= 4:
        return "Send"
    logs = ((tx.get("meta") or {}).get("logMessages") or [])
    joined = " ".join(str(x) for x in logs).lower()
    if "jupiter" in joined or ("route" in joined and "swap" in joined):
        return "Swap"
    if "stake" in joined:
        return "Stake"
    return "Transaction"


def _decimal_token_amount(row: Dict[str, Any]) -> Decimal:
    ui = row.get("uiTokenAmount") if isinstance(row.get("uiTokenAmount"), dict) else {}
    raw = ui.get("uiAmountString")
    if raw is not None:
        try:
            return Decimal(str(raw))
        except InvalidOperation:
            pass
    try:
        amount = Decimal(str(ui.get("amount") or "0"))
        decimals = int(ui.get("decimals") or 0)
        return amount / (Decimal(10) ** decimals)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)


def _format_amount(value: Decimal) -> str:
    value = abs(value)
    if value == 0:
        return "0"
    rendered = f"{value:.8f}".rstrip("0").rstrip(".")
    return rendered if len(rendered) <= 14 else f"{value:.6g}"


def _asset_label(mint: str, token_symbols: Optional[Dict[str, str]] = None) -> str:
    dynamic = str((token_symbols or {}).get(mint) or "").strip()
    return dynamic or _TOKEN_SYMBOLS.get(mint) or f"{mint[:4]}…{mint[-4:]}"


def _wallet_asset_deltas(tx: Dict[str, Any], address: str) -> Dict[str, Decimal]:
    meta = tx.get("meta") or {}
    totals: Dict[str, Decimal] = {}
    owned_ata_indices: set[int] = set()
    for sign, field in ((Decimal(-1), "preTokenBalances"), (Decimal(1), "postTokenBalances")):
        rows = meta.get(field) or []
        for row in rows:
            if not isinstance(row, dict) or str(row.get("owner") or "") != address:
                continue
            mint = str(row.get("mint") or "")
            if mint:
                totals[mint] = totals.get(mint, Decimal(0)) + sign * _decimal_token_amount(row)
                if mint != "So11111111111111111111111111111111111111112":
                    acc_idx = row.get("accountIndex")
                    if type(acc_idx) is int and acc_idx >= 0:
                        owned_ata_indices.add(acc_idx)

    keys = _account_keys_from_tx(tx)
    _, _, wallet_fee = _fee_evidence(tx, address)
    if address in keys:
        index = keys.index(address)
        pre = meta.get("preBalances") or []
        post = meta.get("postBalances") or []
        if index < len(pre) and index < len(post):
            try:
                lamports = Decimal(str(post[index])) - Decimal(str(pre[index]))
                # Separate wallet-paid fees from asset movement on both buy
                # and sell legs. Sponsored fees must never alter this wallet.
                if wallet_fee is not None:
                    lamports += Decimal(wallet_fee)
                for ata_idx in owned_ata_indices:
                    if ata_idx != index and ata_idx < len(pre) and ata_idx < len(post):
                        try:
                            lamports += Decimal(str(post[ata_idx])) - Decimal(str(pre[ata_idx]))
                        except (InvalidOperation, TypeError, ValueError):
                            pass
                sol_delta = lamports / Decimal(1_000_000_000)
                if sol_delta:
                    totals["So11111111111111111111111111111111111111112"] = (
                        totals.get("So11111111111111111111111111111111111111112", Decimal(0))
                        + sol_delta
                    )
            except (InvalidOperation, TypeError, ValueError):
                pass
    return {mint: value for mint, value in totals.items() if value != 0}


def _detail_from_tx(
    tx: Optional[Dict[str, Any]],
    signature: str,
    address: str,
    activity_type: str,
    token_symbols: Optional[Dict[str, str]] = None,
) -> str:
    if not tx:
        return f"{signature[:8]}…"
    meta = tx.get("meta") or {}
    err = meta.get("err")
    if err:
        return "交易失败"
    deltas = _wallet_asset_deltas(tx, address)
    negative = [(mint, value) for mint, value in deltas.items() if value < 0]
    positive = [(mint, value) for mint, value in deltas.items() if value > 0]
    negative.sort(key=lambda row: abs(row[1]), reverse=True)
    positive.sort(key=lambda row: abs(row[1]), reverse=True)

    if activity_type == "Swap" and negative and positive:
        spent_mint, spent = negative[0]
        got_mint, got = positive[0]
        return (
            f"{_format_amount(spent)} {_asset_label(spent_mint, token_symbols)} → "
            f"{_format_amount(got)} {_asset_label(got_mint, token_symbols)}"
        )
    if negative:
        mint, value = negative[0]
        prefix = "发送" if activity_type == "Send" else "支出"
        return f"{prefix} {_format_amount(value)} {_asset_label(mint, token_symbols)}"
    if positive:
        mint, value = positive[0]
        return f"收到 {_format_amount(value)} {_asset_label(mint, token_symbols)}"
    return f"查看交易 {signature[:8]}…"


def _structured_deltas(
    tx: Optional[Dict[str, Any]],
    address: str,
    token_symbols: Optional[Dict[str, str]] = None,
) -> List[Dict[str, str]]:
    if not tx:
        return []
    return [
        {
            "mint": mint,
            "symbol": _asset_label(mint, token_symbols),
            "amount": format(value, "f"),
        }
        for mint, value in sorted(_wallet_asset_deltas(tx, address).items())
    ]


def _parse_activity_transaction(
    activity: Dict[str, Any],
    tx: Dict[str, Any],
    address: str,
    token_symbols: Optional[Dict[str, str]],
) -> Dict[str, Any]:
    """One parser for both newly discovered and persisted transaction rows."""
    meta = tx.get("meta")
    if not isinstance(meta, dict) or not isinstance(tx.get("transaction"), dict):
        return activity
    signature = str(activity.get("signature") or activity.get("id") or "")
    has_err = bool(activity.get("err")) or activity.get("status") == "Failed" or meta.get("err") is not None
    activity_type = _classify_activity(tx, has_err)
    if activity_type == "Transaction":
        deltas = _wallet_asset_deltas(tx, address)
        if any(value < 0 for value in deltas.values()) and any(value > 0 for value in deltas.values()):
            # Jupiter V2 may use new routing programs: opposing asset legs are
            # stronger evidence than an inevitably incomplete program list.
            activity_type = "Swap"
    fee_lamports, fee_payer, wallet_fee_lamports = _fee_evidence(tx, address)
    return {
        **activity,
        "type": activity_type,
        "detail": _detail_from_tx(tx, signature, address, activity_type, token_symbols),
        "status": "Failed" if has_err else "Success",
        "err": has_err,
        "asset_deltas": _structured_deltas(tx, address, token_symbols),
        "fee_lamports": fee_lamports,
        "fee_payer": fee_payer,
        "wallet_fee_lamports": wallet_fee_lamports,
        "fee_evidence_version": 1,
    }


_ACTIVITY_EXECUTOR: Optional[ThreadPoolExecutor] = None
_ACTIVITY_EXECUTOR_LOCK = threading.Lock()


def get_activity_executor() -> ThreadPoolExecutor:
    """Return the shared bounded threadpool for Solana activity enrichment."""
    global _ACTIVITY_EXECUTOR
    with _ACTIVITY_EXECUTOR_LOCK:
        if _ACTIVITY_EXECUTOR is None:
            try:
                raw_workers = int(os.getenv("SOLANA_ACTIVITY_POOL_MAX_WORKERS", "16"))
            except (TypeError, ValueError):
                raw_workers = 16
            workers = max(2, min(raw_workers, 64))
            _ACTIVITY_EXECUTOR = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="solana-activity",
            )
        return _ACTIVITY_EXECUTOR


def shutdown_activity_executor(*, wait: bool = False) -> None:
    """Shut down and clear the shared activity enrichment threadpool."""
    global _ACTIVITY_EXECUTOR
    with _ACTIVITY_EXECUTOR_LOCK:
        executor = _ACTIVITY_EXECUTOR
        _ACTIVITY_EXECUTOR = None
    if executor is not None:
        executor.shutdown(wait=wait, cancel_futures=True)


def enrich_solana_activity_rows(
    address: str,
    activity_rows: List[Dict[str, Any]],
    *,
    rpc: Callable[[str, List[Any]], Any],
    enrich_limit: int = 12,
    enrich_workers: int = 4,
    token_symbols: Optional[Dict[str, str]] = None,
    deadline_seconds: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Reparse up to ``enrich_limit`` existing rows, without listing signatures.

    Current-version rows are skipped. RPC failures, malformed results and a
    total deadline preserve the input row, including any earlier evidence.
    """
    rows = [dict(row) for row in activity_rows if isinstance(row, dict)]
    addr = (address or "").strip()
    limit = max(0, min(int(enrich_limit), 50))
    deadline_at = monotonic() + max(0.0, float(deadline_seconds)) if deadline_seconds is not None else None
    if not addr or not limit or (deadline_at is not None and monotonic() >= deadline_at):
        return rows
    jobs: List[tuple[int, str]] = []
    for i, row in enumerate(rows):
        version = row.get("fee_evidence_version")
        if type(version) is int and version >= 1:
            continue
        signature = str(row.get("signature") or row.get("id") or "").strip()
        if signature:
            jobs.append((i, signature))
        if len(jobs) == limit:
            break
    if not jobs:
        return rows

    def fetch_and_parse(index: int, signature: str) -> Dict[str, Any]:
        if deadline_at is not None and monotonic() >= deadline_at:
            return rows[index]
        try:
            tx = rpc("getTransaction", [signature, {
                "encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
            }])
            if isinstance(tx, dict):
                return _parse_activity_transaction(rows[index], tx, addr, token_symbols)
        except Exception:
            pass
        return rows[index]

    # Even a single worker must respect the total deadline: a slow RPC cannot
    # block the caller beyond it. Use the shared bounded pool with a sliding window.
    max_in_flight = max(1, min(int(enrich_workers or 1), 8, len(jobs)))
    executor = get_activity_executor()
    job_iter = iter(jobs)
    pending: Dict[Future[Dict[str, Any]], int] = {}

    def _submit_next() -> bool:
        if deadline_at is not None and monotonic() >= deadline_at:
            return False
        nxt = next(job_iter, None)
        if nxt is None:
            return False
        idx, sig = nxt
        pending[executor.submit(fetch_and_parse, idx, sig)] = idx
        return True

    while len(pending) < max_in_flight and _submit_next():
        pass

    while pending:
        remaining = max(0.0, deadline_at - monotonic()) if deadline_at is not None else None
        if remaining is not None and remaining <= 0.0:
            break
        done, _ = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
        if not done:
            break
        for future in done:
            row_idx = pending.pop(future)
            try:
                rows[row_idx] = future.result()
            except Exception:
                pass
            if len(pending) < max_in_flight:
                _submit_next()

    for future in pending:
        future.cancel()
    return rows


def fetch_solana_activities(
    address: str,
    *,
    rpc: Callable[[str, List[Any]], Any],
    limit: int = 20,
    enrich_limit: int = 12,
    enrich_workers: int = 1,
    token_symbols: Optional[Dict[str, str]] = None,
    deadline_seconds: Optional[float] = None,
    before: Optional[str] = None,
    until: Optional[str] = None,
    max_pages: int = 1,
) -> List[Dict[str, Any]]:
    """List recent signatures and enrich a bounded subset with transaction data."""
    addr = (address or "").strip()
    if not addr:
        return []
    lim = max(1, min(int(limit or 20), 50))
    started_at = monotonic()
    pages = max(1, min(int(max_pages or 1), 10))
    cursor_before = str(before) if before else None
    until_sig = str(until).strip() if until else None
    sig_rows: List[Dict[str, Any]] = []
    seen_sigs: set[str] = set()
    for _page_idx in range(pages):
        if deadline_seconds is not None and (monotonic() - started_at) >= max(0.0, float(deadline_seconds) - 0.5):
            if _page_idx > 0:
                break
        signature_options: Dict[str, Any] = {"limit": lim}
        if cursor_before:
            signature_options["before"] = cursor_before
        if until_sig:
            signature_options["until"] = until_sig
        page = rpc("getSignaturesForAddress", [addr, signature_options]) or []
        if not isinstance(page, list) or not page:
            break
        hit_until = False
        for row in page:
            if not isinstance(row, dict):
                continue
            sig = str(row.get("signature") or "").strip()
            if until_sig and sig == until_sig:
                hit_until = True
                break
            if sig and sig not in seen_sigs:
                seen_sigs.add(sig)
                sig_rows.append(row)
        if hit_until or len(page) < lim or not until_sig:
            break
        last_sig = str(page[-1].get("signature") or "").strip() if isinstance(page[-1], dict) else ""
        if not last_sig or last_sig == cursor_before:
            break
        cursor_before = last_sig
    activities = []
    for row in sig_rows:
        if not isinstance(row, dict):
            continue
        signature = str(row.get("signature") or "").strip()
        if not signature:
            continue
        has_err = row.get("err") is not None
        block_time = row.get("blockTime")
        activities.append({
            "id": signature, "signature": signature, "type": "Transaction",
            "detail": f"签名 {signature[:8]}…", "status": "Failed" if has_err else "Success",
            "explorer_url": f"https://solscan.io/tx/{signature}",
            "block_time": block_time, "time": _iso_from_block_time(block_time), "err": has_err,
            "asset_deltas": [], "fee_lamports": None, "fee_payer": None,
            "wallet_fee_lamports": None, "fee_evidence_version": None,
        })
    remaining = max(0.0, float(deadline_seconds) - (monotonic() - started_at)) if deadline_seconds is not None else None
    return enrich_solana_activity_rows(
        addr, activities, rpc=rpc, enrich_limit=enrich_limit, enrich_workers=enrich_workers,
        token_symbols=token_symbols, deadline_seconds=remaining,
    )


def pick_solana_address(connections: List[Dict[str, Any]], user_id: str = "") -> str:
    """从画像 connections 或 user_id 推导 Solana 地址。"""
    for row in connections or []:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("chain_id") or "").strip().lower()
        addr = str(row.get("address") or "").strip()
        if addr and ("solana" in cid or cid == "solana"):
            return addr
    uid = (user_id or "").strip()
    if uid.startswith("addr_sol_") and len(uid) > len("addr_sol_"):
        return uid[len("addr_sol_") :]
    return ""
