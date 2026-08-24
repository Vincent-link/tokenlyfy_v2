"""Jupiter strict token 列表搜索（供 Arena 任意 SPL 选择）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from hello_agents.wallet.solana_fetcher import WSOL_MINT, _jupiter_token_meta
from hello_agents.wallet.solana_known_mints import KNOWN_SOLANA_SYMBOLS

# 常见 mint 默认 decimals（列表缺失时回退）
_KNOWN_DECIMALS: Dict[str, int] = {
    WSOL_MINT: 9,
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 6,
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": 6,
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": 6,
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263": 5,
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So": 9,
}


def _row_decimals(mint: str, meta: Dict[str, str]) -> int:
    raw = (meta.get("decimals") or "").strip()
    if raw.isdigit():
        return int(raw)
    if mint in _KNOWN_DECIMALS:
        return _KNOWN_DECIMALS[mint]
    # 未知 SPL 常见 6/9；保守用 6，用户可在预览失败时换 token
    return 6


def _to_token_row(mint: str, meta: Dict[str, str]) -> Dict[str, Any]:
    symbol = (meta.get("symbol") or KNOWN_SOLANA_SYMBOLS.get(mint) or mint[:4]).strip()
    if mint == WSOL_MINT:
        symbol = "SOL"
    return {
        "mint": mint,
        "symbol": symbol,
        "name": (meta.get("name") or symbol).strip(),
        "logo_uri": meta.get("logo_uri") or "",
        "decimals": _row_decimals(mint, meta),
    }


def search_tokens(query: str, *, limit: int = 20) -> List[Dict[str, Any]]:
    """按 symbol / name / mint 前缀搜索；空查询返回 SOL/USDC 等热门。"""
    q = (query or "").strip()
    lim = max(1, min(int(limit or 20), 50))
    meta = _jupiter_token_meta()

    hot = [
        WSOL_MINT,
        "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
        "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
        "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So",
    ]

    if not q:
        out: List[Dict[str, Any]] = []
        for mint in hot:
            row_meta = meta.get(mint) or {"symbol": KNOWN_SOLANA_SYMBOLS.get(mint, ""), "name": "", "logo_uri": "", "decimals": ""}
            out.append(_to_token_row(mint, row_meta))
        return out[:lim]

    q_lower = q.lower()
    scored: List[tuple[int, Dict[str, Any]]] = []

    # 精确 mint
    if q in meta:
        scored.append((0, _to_token_row(q, meta[q])))

    for mint, row in meta.items():
        if q == mint:
            continue
        sym = (row.get("symbol") or "").lower()
        name = (row.get("name") or "").lower()
        mint_l = mint.lower()
        score: Optional[int] = None
        if sym == q_lower:
            score = 1
        elif sym.startswith(q_lower):
            score = 2
        elif q_lower in sym or q_lower in name:
            score = 3
        elif mint_l.startswith(q_lower):
            score = 4
        if score is None:
            continue
        scored.append((score, _to_token_row(mint, row)))

    scored.sort(key=lambda x: (x[0], x[1]["symbol"].upper()))
    # 去重 mint
    seen = set()
    out = []
    for _, row in scored:
        m = row["mint"]
        if m in seen:
            continue
        seen.add(m)
        out.append(row)
        if len(out) >= lim:
            break
    return out


def get_token_by_mint(mint: str) -> Optional[Dict[str, Any]]:
    m = (mint or "").strip()
    if not m:
        return None
    meta = _jupiter_token_meta()
    row = meta.get(m)
    if row:
        return _to_token_row(m, row)
    if m in KNOWN_SOLANA_SYMBOLS:
        return _to_token_row(m, {"symbol": KNOWN_SOLANA_SYMBOLS[m], "name": KNOWN_SOLANA_SYMBOLS[m], "logo_uri": "", "decimals": ""})
    return {
        "mint": m,
        "symbol": m[:4],
        "name": m,
        "logo_uri": "",
        "decimals": _KNOWN_DECIMALS.get(m, 6),
    }
