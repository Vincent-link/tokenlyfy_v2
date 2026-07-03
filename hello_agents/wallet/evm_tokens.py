"""EVM 链常用 ERC20 预置（地址、符号、小数位）及环境变量追加。"""

from __future__ import annotations

import os
import re
from typing import Dict, List, Tuple

from .balance_types import ChainId

# (checksummed lowercase address, symbol, decimals)
TokenPreset = Tuple[str, str, int]

# Ethereum mainnet
ETHEREUM_PRESETS: List[TokenPreset] = [
    ("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", "USDC", 6),
    ("0xdac17f958d2ee523a2206206994597c13d831ec7", "USDT", 6),
    ("0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", "WETH", 18),
    ("0x6b175474e89094c44da98b954eedeac495271d0f", "DAI", 18),
    ("0x2260fac5e5542a773aa44fbcfedf7c193bc2c599", "WBTC", 8),
    ("0x514910771af9ca656af840dff83e8264ecf986ca", "LINK", 18),
    ("0x1f9840a85d5af5bf1d1762f925bdaddc4201f984", "UNI", 18),
    ("0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9", "AAVE", 18),
    ("0xae7ab96520de3a18e5e111b5eaab095312d7fe84", "stETH", 18),
    ("0xbe9895146f7af43049d7fcb7d8a79d2caa770910", "cbETH", 18),
    ("0x6982508145454ce325d3e1903366c2f1372bf0c8", "PEPE", 18),
    ("0x95ad61b0a150d79219dcf64e1e6cc01f0b64c4ce", "SHIB", 18),
]

# BSC (56)
BSC_PRESETS: List[TokenPreset] = [
    ("0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d", "USDC", 18),
    ("0x55d398326f99059ff775485246999027b3197955", "USDT", 18),
    ("0xe9e7cea3dedca5984780bafc599bd69add087d56", "BUSD", 18),
    ("0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c", "WBNB", 18),
    ("0x2170ed0880ac9a755fd29b2688956bd959f933f8", "ETH", 18),
    ("0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c", "BTCB", 18),
]

# Polygon (137)
POLYGON_PRESETS: List[TokenPreset] = [
    ("0x3c499c542cef5e3811e1192ce70d8cc03d5c3359", "USDC", 6),
    ("0xc2132d05d31c914a87c6611c10748aeb04b58e8f", "USDT", 6),
    ("0x0d500b1d8e8ef31e21c99d1db9a6444d3adf1270", "WMATIC", 18),
    ("0x7ceb23fd6bc0add59e62ac25578270cff1b9f619", "WETH", 18),
    ("0x1bfd67037b42cf73acf2047067bd4f2c47d9bfd6", "WBTC", 8),
    ("0x8f3cf7ad23cd3cadbd9735aff958023239c6a063", "DAI", 18),
]

_PRESETS_BY_CHAIN: Dict[ChainId, List[TokenPreset]] = {
    ChainId.ETHEREUM: ETHEREUM_PRESETS,
    ChainId.BSC: BSC_PRESETS,
    ChainId.POLYGON: POLYGON_PRESETS,
}

_ENV_EXTRA: Dict[ChainId, str] = {
    ChainId.ETHEREUM: "ETHEREUM_ERC20_EXTRA",
    ChainId.BSC: "BSC_ERC20_EXTRA",
    ChainId.POLYGON: "POLYGON_ERC20_EXTRA",
}

_ADDR_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")


def preset_map_for_chain(chain_id: ChainId) -> Dict[str, Tuple[str, int]]:
    """address lowercase -> (symbol, decimals)"""
    out: Dict[str, Tuple[str, int]] = {}
    for addr, sym, dec in _PRESETS_BY_CHAIN.get(chain_id, []):
        out[addr.lower()] = (sym, dec)
    return out


def extra_addresses_from_env(chain_id: ChainId) -> List[str]:
    key = _ENV_EXTRA.get(chain_id)
    if not key:
        return []
    raw = os.environ.get(key, "").strip()
    if not raw:
        return []
    parts = [p.strip() for p in raw.split(",")]
    return [p for p in parts if _ADDR_RE.match(p)]


def merged_contract_addresses(
    chain_id: ChainId,
    user_token_contracts: List[str] | None,
    include_presets: bool = True,
) -> List[str]:
    """预置（可选）+ 环境追加 + 构造函数传入，去重后保持顺序。"""
    seen: set[str] = set()
    out: List[str] = []
    if include_presets:
        for addr, _, _ in _PRESETS_BY_CHAIN.get(chain_id, []):
            lo = addr.lower()
            if lo not in seen:
                seen.add(lo)
                out.append(addr)
    for a in extra_addresses_from_env(chain_id):
        lo = a.lower()
        if lo not in seen:
            seen.add(lo)
            out.append(a if a.startswith("0x") else "0x" + a)
    for c in user_token_contracts or []:
        c = (c or "").strip()
        if not _ADDR_RE.match(c):
            continue
        lo = c.lower()
        if lo not in seen:
            seen.add(lo)
            out.append(c)
    return out
