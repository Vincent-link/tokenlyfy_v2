"""Canonical Solana mint constants shared by chat and execution code."""

from typing import Dict, Set

SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
JUP_MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"

CORE_MINT_BY_SYMBOL: Dict[str, str] = {
    "SOL": SOL_MINT,
    "USDC": USDC_MINT,
    "USDT": USDT_MINT,
    "JUP": JUP_MINT,
}
CORE_MINTS: Set[str] = set(CORE_MINT_BY_SYMBOL.values())
