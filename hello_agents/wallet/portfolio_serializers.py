"""投资组合 API：将 ChainBalance 转为前端可用的代币行（含名称、Logo）。"""

from __future__ import annotations

from typing import Any, Dict, List

from .balance_types import ChainBalance, ChainId


def serialize_portfolio_token_rows(bal: ChainBalance) -> List[Dict[str, Any]]:
    """原生 + SPL/ERC20 一行一个 dict，供 by_chain_tokens 使用。"""
    nat_name = {
        ChainId.SOLANA: "Solana",
        ChainId.ETHEREUM: "Ethereum",
        ChainId.BSC: "BNB Chain",
        ChainId.POLYGON: "Polygon",
    }.get(bal.chain_id, bal.native.symbol)

    rows: List[Dict[str, Any]] = [
        {
            "kind": "native",
            "symbol": bal.native.symbol,
            "name": nat_name,
            "amount_human": bal.native.amount_human,
            "decimals": bal.native.decimals,
            "usd_estimate": bal.native.usd_estimate,
            "logo_uri": bal.native.logo_uri,
            "mint": None,
        }
    ]
    for t in bal.tokens:
        sym = (t.symbol or "").strip()
        if not sym:
            sym = t.mint[:8] + "…" if len(t.mint) > 8 else t.mint
        nm = (t.name or "").strip() or sym
        rows.append(
            {
                "kind": "token",
                "symbol": sym,
                "name": nm,
                "amount_human": t.amount_human,
                "decimals": t.decimals,
                "usd_estimate": t.usd_estimate,
                "logo_uri": t.logo_uri,
                "mint": t.mint,
            }
        )
    return rows
