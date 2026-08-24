"""Solana 近期活动：getSignaturesForAddress + 轻量交易分类。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from time import monotonic
from typing import Any, Callable, Dict, List, Optional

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
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": "JUP",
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
            if isinstance(pubkey, str):
                out.append(pubkey)
    return out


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
    for sign, field in ((Decimal(-1), "preTokenBalances"), (Decimal(1), "postTokenBalances")):
        rows = meta.get(field) or []
        for row in rows:
            if not isinstance(row, dict) or str(row.get("owner") or "") != address:
                continue
            mint = str(row.get("mint") or "")
            if mint:
                totals[mint] = totals.get(mint, Decimal(0)) + sign * _decimal_token_amount(row)

    keys = _account_keys_from_tx(tx)
    if address in keys:
        index = keys.index(address)
        pre = meta.get("preBalances") or []
        post = meta.get("postBalances") or []
        if index < len(pre) and index < len(post):
            try:
                lamports = Decimal(str(post[index])) - Decimal(str(pre[index]))
                # fee payer 的余额变化包含网络费；详情展示资产变化，手续费在 Solscan 中另看。
                if index == 0 and lamports < 0:
                    lamports += Decimal(str(meta.get("fee") or 0))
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


def fetch_solana_activities(
    address: str,
    *,
    rpc: Callable[[str, List[Any]], Any],
    limit: int = 20,
    enrich_limit: int = 12,
    enrich_workers: int = 1,
    token_symbols: Optional[Dict[str, str]] = None,
    deadline_seconds: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    拉取地址近期签名，并对前 enrich_limit 笔做 getTransaction 分类。
    rpc(method, params) -> result
    """
    addr = (address or "").strip()
    if not addr:
        return []
    lim = max(1, min(int(limit or 20), 50))
    enrich_n = max(0, min(int(enrich_limit or 12), lim))
    deadline_at = (
        monotonic() + max(0.1, float(deadline_seconds))
        if deadline_seconds is not None
        else None
    )

    sig_rows = rpc(
        "getSignaturesForAddress",
        [addr, {"limit": lim}],
    ) or []
    if not isinstance(sig_rows, list):
        sig_rows = []

    def fetch_transaction(signature: str) -> Optional[Dict[str, Any]]:
        try:
            tx = rpc(
                "getTransaction",
                [
                    signature,
                    {
                        "encoding": "jsonParsed",
                        "maxSupportedTransactionVersion": 0,
                    },
                ],
            )
        except Exception:
            return None
        return tx if isinstance(tx, dict) else None

    # getTransaction dominates the endpoint latency. Fetch a small, bounded
    # number concurrently, then assemble the response in signature order.
    # The default remains sequential for generic/test RPC callables; the API
    # explicitly opts into concurrency for its stateless HTTP RPC client.
    transactions: Dict[int, Dict[str, Any]] = {}
    enrichment_jobs: List[tuple[int, str]] = []
    for i, row in enumerate(sig_rows[:enrich_n]):
        if not isinstance(row, dict):
            continue
        signature = str(row.get("signature") or "").strip()
        if signature:
            enrichment_jobs.append((i, signature))

    worker_count = max(1, min(int(enrich_workers or 1), 8, len(enrichment_jobs) or 1))
    if enrichment_jobs and (deadline_at is None or monotonic() < deadline_at):
        if worker_count == 1:
            for i, signature in enrichment_jobs:
                if deadline_at is not None and monotonic() >= deadline_at:
                    break
                tx = fetch_transaction(signature)
                if tx is not None:
                    transactions[i] = tx
        else:
            executor = ThreadPoolExecutor(
                max_workers=worker_count,
                thread_name_prefix="solana-activity",
            )
            future_indexes = {
                executor.submit(fetch_transaction, signature): i
                for i, signature in enrichment_jobs
            }
            remaining = None
            if deadline_at is not None:
                remaining = max(0.0, deadline_at - monotonic())
            completed, pending = wait(future_indexes, timeout=remaining)
            for future in completed:
                try:
                    tx = future.result()
                except Exception:
                    tx = None
                if tx is not None:
                    transactions[future_indexes[future]] = tx
            for future in pending:
                future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)

    activities: List[Dict[str, Any]] = []
    for i, row in enumerate(sig_rows):
        if not isinstance(row, dict):
            continue
        signature = str(row.get("signature") or "").strip()
        if not signature:
            continue
        has_err = row.get("err") is not None
        block_time = row.get("blockTime")
        status = "Failed" if has_err else "Success"
        activity_type = "Transaction"
        detail = f"签名 {signature[:8]}…"
        asset_deltas: List[Dict[str, str]] = []
        fee_lamports = 0

        if i < enrich_n:
            tx = transactions.get(i)
            if tx is not None:
                activity_type = _classify_activity(tx, has_err)
                if activity_type == "Transaction":
                    deltas = _wallet_asset_deltas(tx, addr)
                    if any(value < 0 for value in deltas.values()) and any(
                        value > 0 for value in deltas.values()
                    ):
                        # Jupiter V2 可能经由新的路由程序执行；双向资产变化比维护
                        # 一份易过期的 program id 白名单更可靠。
                        activity_type = "Swap"
                detail = _detail_from_tx(
                    tx,
                    signature,
                    addr,
                    activity_type,
                    token_symbols,
                )
                asset_deltas = _structured_deltas(tx, addr, token_symbols)
                try:
                    fee_lamports = int((tx.get("meta") or {}).get("fee") or 0)
                except (TypeError, ValueError):
                    fee_lamports = 0

        activities.append(
            {
                "id": signature,
                "type": activity_type,
                "detail": detail,
                "status": status,
                "signature": signature,
                "explorer_url": f"https://solscan.io/tx/{signature}",
                "block_time": block_time,
                "time": _iso_from_block_time(block_time),
                "err": bool(has_err),
                "asset_deltas": asset_deltas,
                "fee_lamports": fee_lamports,
            }
        )
    return activities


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
