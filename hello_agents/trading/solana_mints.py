"""常见 SPL 符号 <-> mint（交易卡片与 Jupiter 路由）。"""

from __future__ import annotations

from typing import Optional

from hello_agents.wallet.solana_known_mints import KNOWN_SOLANA_SYMBOLS

from .solana_cluster import is_devnet

WSOL_MINT = "So11111111111111111111111111111111111111112"
DEVNET_USDC_MINT = "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU"

_SYMBOL_TO_MINT: dict[str, str] = {}
for mint, sym in KNOWN_SOLANA_SYMBOLS.items():
    _SYMBOL_TO_MINT[sym.upper()] = mint
_SYMBOL_TO_MINT["SOL"] = WSOL_MINT
_SYMBOL_TO_MINT["WSOL"] = WSOL_MINT

if is_devnet():
    _SYMBOL_TO_MINT["USDC"] = DEVNET_USDC_MINT
    _SYMBOL_TO_MINT["JUP"] = WSOL_MINT

# 常见精度（Jupiter exact-in 需原子单位）
TOKEN_DECIMALS: dict[str, int] = {
    WSOL_MINT: 9,
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": 6,
    DEVNET_USDC_MINT: 6,
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": 6,
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": 6,
}


def resolve_mint(symbol: str) -> Optional[str]:
    s = (symbol or "").strip().upper()
    if not s:
        return None
    return _SYMBOL_TO_MINT.get(s)


def token_decimals(mint: str) -> int:
    return TOKEN_DECIMALS.get(mint, 6)
