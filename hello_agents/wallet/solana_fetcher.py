"""Solana 余额：原生 SOL + SPL Token / Token-2022（jsonParsed 聚合 + Jupiter 符号与美元价）。"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from hello_agents.infrastructure.http_client import http_get, http_post

from .balance_types import ChainId, ChainBalance, NativeBalance, TokenBalance
from .fetcher import ChainBalanceFetcher
from .solana_known_mints import KNOWN_SOLANA_SYMBOLS
from .solana_stake import fetch_native_stake_positions

# SPL Token / Token-2022
TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
# 与 Jupiter 价格接口一致，用于原生 SOL 美元计价
WSOL_MINT = "So11111111111111111111111111111111111111112"

JUPITER_PRICE_URL = "https://lite-api.jup.ag/price/v3"
JUPITER_TOKEN_LIST_URLS = (
    "https://token.jup.ag/strict",
    "https://cache.jup.ag/tokens/strict.json",
)
JUPITER_TOKENS_V2_DEFAULT_URL = "https://api.jup.ag/tokens/v2"

# Jupiter 未收录时的 SOL 图标
FALLBACK_SOL_LOGO_URI = (
    "https://assets.coingecko.com/coins/images/4128/large/solana.png"
)

_CACHE_LOCK = threading.Lock()
_JUPITER_TOKENS_TTL_SECONDS = 6 * 3600
_JUPITER_V2_ATTEMPTED_MAX = 4096
_jupiter_tokens_memo: Optional[Dict[str, Dict[str, str]]] = None
_jupiter_tokens_loaded_at: float = 0.0
_jupiter_v2_lookup_attempted: set[str] = set()


def _lamports_to_sol(lamports: int) -> str:
    if lamports == 0:
        return "0"
    return f"{lamports / 1e9:.9f}".rstrip("0").rstrip(".")


def _fmt_human(raw: int, decimals: int) -> str:
    if raw == 0:
        return "0"
    d = max(0, min(decimals, 18))
    s = f"{raw / (10 ** d):.{d}f}".rstrip("0").rstrip(".")
    return s


def _fmt_usd(v: float) -> str:
    if v >= 1000:
        return f"{v:,.2f}"
    return f"{v:.2f}"


def _jupiter_token_meta() -> Dict[str, Dict[str, str]]:
    """Jupiter token 列表：mint -> symbol / name / logo_uri（带锁与 TTL 的进程内缓存）。"""
    global _jupiter_tokens_memo, _jupiter_tokens_loaded_at
    now = time.monotonic()
    with _CACHE_LOCK:
        if (
            _jupiter_tokens_memo is not None
            and (now - _jupiter_tokens_loaded_at) < _JUPITER_TOKENS_TTL_SECONDS
        ):
            return _jupiter_tokens_memo
    out: Dict[str, Dict[str, str]] = {}
    for url in JUPITER_TOKEN_LIST_URLS:
        try:
            r = http_get(url, timeout=20, follow_redirects=True)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list):
                for x in data:
                    if not isinstance(x, dict):
                        continue
                    addr = x.get("address")
                    if not isinstance(addr, str) or not addr:
                        continue
                    logo = x.get("logoURI") or x.get("logo_uri") or ""
                    sym = x.get("symbol") or ""
                    name = x.get("name") or ""
                    decimals_raw = x.get("decimals")
                    try:
                        decimals = str(int(decimals_raw)) if decimals_raw is not None else ""
                    except (TypeError, ValueError):
                        decimals = ""
                    out[addr] = {
                        "symbol": sym,
                        "name": name,
                        "logo_uri": logo if isinstance(logo, str) else "",
                        "decimals": decimals,
                    }
                if out:
                    break
        except Exception:
            continue
    for mint, sym in KNOWN_SOLANA_SYMBOLS.items():
        if mint not in out:
            out[mint] = {"symbol": sym, "name": sym, "logo_uri": ""}
        else:
            if not out[mint].get("symbol"):
                out[mint]["symbol"] = sym
            if not out[mint].get("name"):
                out[mint]["name"] = sym
    with _CACHE_LOCK:
        _jupiter_tokens_memo = out
        _jupiter_tokens_loaded_at = time.monotonic()
    return out


def _enrich_jupiter_token_meta_for_mints(
    meta: Dict[str, Dict[str, str]],
    mints: List[str],
) -> Dict[str, Dict[str, str]]:
    """用 Tokens V2 按持仓 mint 补齐 strict 列表缺失的名称、符号和图标。

    Tokens V2 的 search 支持逗号分隔的精确 mint；单钱包批量查询可避免逐币请求，
    并通过有界进程内 attempted 集合避免 60 秒资产轮询反复消耗 Jupiter 配额。
    """
    candidates: List[str] = []
    with _CACHE_LOCK:
        for mint in dict.fromkeys(mints):
            if not mint or mint in _jupiter_v2_lookup_attempted:
                continue
            current = meta.get(mint) or {}
            if not current.get("symbol") or not current.get("name") or not current.get("logo_uri"):
                candidates.append(mint)
    if not candidates:
        return meta

    base_url = (
        os.getenv("JUPITER_TOKENS_V2_URL") or JUPITER_TOKENS_V2_DEFAULT_URL
    ).rstrip("/")
    api_key = (os.getenv("JUPITER_API_KEY") or "").strip()
    headers = {"x-api-key": api_key} if api_key else {}
    for index in range(0, len(candidates), 50):
        chunk = candidates[index : index + 50]
        try:
            response = http_get(
                f"{base_url}/search",
                params={"query": ",".join(chunk)},
                headers=headers,
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                continue
            with _CACHE_LOCK:
                for raw in payload:
                    if not isinstance(raw, dict):
                        continue
                    mint = str(raw.get("id") or raw.get("address") or "").strip()
                    if mint not in chunk:
                        continue
                    current = dict(meta.get(mint) or {})
                    symbol = str(raw.get("symbol") or "").strip()
                    name = str(raw.get("name") or symbol).strip()
                    logo = str(
                        raw.get("icon") or raw.get("logoURI") or raw.get("logo_uri") or ""
                    ).strip()
                    if symbol:
                        current["symbol"] = symbol
                    if name:
                        current["name"] = name
                    if logo:
                        current["logo_uri"] = logo
                    decimals_raw = raw.get("decimals")
                    if decimals_raw is not None:
                        try:
                            current["decimals"] = str(int(decimals_raw))
                        except (TypeError, ValueError):
                            pass
                    meta[mint] = current
                if len(_jupiter_v2_lookup_attempted) + len(chunk) > _JUPITER_V2_ATTEMPTED_MAX:
                    _jupiter_v2_lookup_attempted.clear()
                _jupiter_v2_lookup_attempted.update(chunk)
        except Exception:
            # 元数据失败不应阻断余额；下次刷新仍可重试。
            continue
    return meta


def _jupiter_prices_usd(mints: List[str]) -> Dict[str, float]:
    if not mints:
        return {}
    api_key = (os.getenv("JUPITER_API_KEY") or "").strip()
    price_url = (
        os.getenv("JUPITER_PRICE_URL")
        or ("https://api.jup.ag/price/v3" if api_key else JUPITER_PRICE_URL)
    ).strip()
    headers = {"x-api-key": api_key} if api_key else {}
    # Jupiter Price V3 limits each request to at most 50 mints.
    chunk_size = 50
    prices: Dict[str, float] = {}
    for i in range(0, len(mints), chunk_size):
        part = mints[i : i + chunk_size]
        try:
            r = http_get(
                price_url,
                params={"ids": ",".join(part)},
                headers=headers,
                timeout=15,
            )
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, dict):
                continue
            for mint, row in data.items():
                if isinstance(row, dict) and "usdPrice" in row:
                    try:
                        px = float(row["usdPrice"])
                        if math.isfinite(px) and px >= 0:
                            prices[mint] = px
                    except (TypeError, ValueError):
                        pass
        except Exception:
            continue
    return prices


def _parse_json_parsed_token_account(
    item: Dict[str, Any],
) -> Optional[Tuple[str, int, int]]:
    """返回 (mint, raw_amount, decimals)。"""
    acc = item.get("account") or {}
    data = acc.get("data")
    if not isinstance(data, dict):
        return None
    parsed = data.get("parsed")
    if not isinstance(parsed, dict):
        return None
    info = parsed.get("info")
    if not isinstance(info, dict):
        return None
    mint = info.get("mint")
    if not isinstance(mint, str) or not mint:
        return None
    ta = info.get("tokenAmount")
    if not isinstance(ta, dict):
        return None
    amount_s = ta.get("amount")
    try:
        raw = int(amount_s)
    except (TypeError, ValueError):
        return None
    if raw <= 0:
        return None
    try:
        decimals = int(ta.get("decimals", 0))
    except (TypeError, ValueError):
        decimals = 0
    decimals = max(0, min(decimals, 18))
    return (mint, raw, decimals)


def _merge_token_rows(
    rows: List[Tuple[str, int, int]],
) -> Dict[str, Tuple[int, int]]:
    """按 mint 合并 raw；decimals 取首次出现的值。"""
    merged: Dict[str, Tuple[int, int]] = {}
    for mint, raw, dec in rows:
        if mint not in merged:
            merged[mint] = (raw, dec)
        else:
            prev_raw, prev_dec = merged[mint]
            merged[mint] = (prev_raw + raw, prev_dec)
    return merged


class SolanaBalanceFetcher(ChainBalanceFetcher):
    """Solana：getBalance + getTokenAccountsByOwner（经典 + Token-2022，jsonParsed）。"""

    def __init__(self, rpc_url: str, timeout: int = 15):
        self._rpc_url = rpc_url.rstrip("/")
        self._timeout = timeout
        try:
            self._rpc_retries = max(0, min(int(os.getenv("SOLANA_RPC_RETRIES", "2")), 4))
        except ValueError:
            self._rpc_retries = 2
        self._enable_usd = os.environ.get("SOLANA_PORTFOLIO_USD", "1").strip() not in (
            "0",
            "false",
            "no",
        )

    @property
    def chain_id(self) -> ChainId:
        return ChainId.SOLANA

    def _rpc(self, method: str, params: List[Any]) -> Any:
        attempts = self._rpc_retries + 1
        last_error = "网络错误"
        for attempt in range(attempts):
            try:
                resp = http_post(
                    self._rpc_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                    timeout=self._timeout,
                )
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_error = f"HTTP {resp.status_code}"
                    if attempt + 1 < attempts:
                        time.sleep(0.25 * (2**attempt))
                        continue
                resp.raise_for_status()
                data = resp.json()
                if not isinstance(data, dict):
                    raise RuntimeError(
                        "[WALLET_RPC_INVALID_RESPONSE] 链上节点返回无效数据，请稍后重试。"
                    )
                if "error" in data:
                    raise RuntimeError(
                        "[WALLET_RPC_REJECTED] Solana 节点拒绝了余额查询，请稍后重试。"
                    )
                return data.get("result")
            except RuntimeError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                # 不把 RPC URL 写进工具结果；付费 RPC 常把 API key 放在 query 中。
                last_error = type(exc).__name__
                if attempt + 1 < attempts:
                    time.sleep(0.25 * (2**attempt))
        raise RuntimeError(
            "[WALLET_RPC_UNAVAILABLE] "
            f"Solana 节点暂时不可用（连续 {attempts} 次请求失败：{last_error}），"
            "请稍后重试。"
        )

    def _collect_spl_accounts(self, owner: str) -> List[Tuple[str, int, int]]:
        rows: List[Tuple[str, int, int]] = []
        for program in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            token_result = self._rpc(
                "getTokenAccountsByOwner",
                [owner, {"programId": program}, {"encoding": "jsonParsed"}],
            )
            for item in (token_result or {}).get("value", []) or []:
                if not isinstance(item, dict):
                    continue
                parsed = _parse_json_parsed_token_account(item)
                if parsed:
                    rows.append(parsed)
        return rows

    def fetch(self, address: str) -> ChainBalance:
        bal_result = self._rpc("getBalance", [address])
        lamports = int(bal_result.get("value", 0))
        meta = _jupiter_token_meta()
        wsol_logo = (meta.get(WSOL_MINT) or {}).get("logo_uri") or ""
        native_logo = wsol_logo.strip() or FALLBACK_SOL_LOGO_URI
        native = NativeBalance(
            symbol="SOL",
            amount_raw=str(lamports),
            amount_human=_lamports_to_sol(lamports),
            decimals=9,
            usd_estimate=None,
            logo_uri=native_logo,
        )
        merged = _merge_token_rows(self._collect_spl_accounts(address))
        meta = _enrich_jupiter_token_meta_for_mints(meta, list(merged))

        mints_for_price: List[str] = [WSOL_MINT]
        mints_for_price.extend(m for m in merged if m != WSOL_MINT)

        prices: Dict[str, float] = {}
        if self._enable_usd:
            prices = _jupiter_prices_usd(list(dict.fromkeys(mints_for_price)))

        wsol_px = prices.get(WSOL_MINT)
        if wsol_px is not None and lamports > 0:
            sol_usd = (lamports / 1e9) * wsol_px
            native.usd_estimate = _fmt_usd(sol_usd)

        tokens: List[TokenBalance] = []
        for mint, (raw, dec) in merged.items():
            m = meta.get(mint) or {}
            sym = (m.get("symbol") or "").strip()
            name = (m.get("name") or "").strip()
            logo = (m.get("logo_uri") or "").strip()
            if not sym:
                sym = KNOWN_SOLANA_SYMBOLS.get(mint, "")
            if not name:
                name = sym or mint[:8] + "…"
            human = _fmt_human(raw, dec)
            usd_e: Optional[str] = None
            px = prices.get(mint)
            if self._enable_usd and px is not None:
                try:
                    amt = raw / (10**dec)
                    usd_e = _fmt_usd(amt * px)
                except Exception:
                    pass
            tokens.append(
                TokenBalance(
                    mint=mint,
                    symbol=sym,
                    name=name,
                    decimals=dec,
                    amount_raw=str(raw),
                    amount_human=human,
                    usd_estimate=usd_e,
                    logo_uri=logo or None,
                )
            )

        # 美元价值降序（无则按 raw 量）
        def sort_key(t: TokenBalance) -> Tuple[float, int]:
            if t.usd_estimate:
                try:
                    return (-float(t.usd_estimate.replace(",", "")), int(t.amount_raw))
                except ValueError:
                    pass
            try:
                return (0.0, -int(t.amount_raw))
            except ValueError:
                return (0.0, 0)

        tokens.sort(key=sort_key)

        stake_positions = fetch_native_stake_positions(
            self._rpc,
            address,
            prices.get(WSOL_MINT) if self._enable_usd else None,
            self._enable_usd,
        )

        return ChainBalance(
            chain_id=ChainId.SOLANA,
            address=address,
            native=native,
            tokens=tokens,
            positions=stake_positions,
        )
