"""EVM 原生 / 预置代币 Logo（Coingecko 等稳定 CDN）。"""

from __future__ import annotations

from typing import Dict, Optional

from .balance_types import ChainId

NATIVE_LOGO_URI: Dict[ChainId, str] = {
    ChainId.ETHEREUM: "https://assets.coingecko.com/coins/images/279/large/ethereum.png",
    ChainId.BSC: "https://assets.coingecko.com/coins/images/825/large/bnb-icon2_2x.png",
    ChainId.POLYGON: "https://assets.coingecko.com/coins/images/4713/large/polygon.png",
}

# 地址小写 -> logo
_ETHEREUM: Dict[str, str] = {
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": "https://assets.coingecko.com/coins/images/6319/large/usdc.png",
    "0xdac17f958d2ee523a2206206994597c13d831ec7": "https://assets.coingecko.com/coins/images/325/large/Tether.png",
    "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": "https://assets.coingecko.com/coins/images/2518/large/weth.png",
    "0x6b175474e89094c44da98b954eedeac495271d0f": "https://assets.coingecko.com/coins/images/9956/large/4943.png",
    "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599": "https://assets.coingecko.com/coins/images/7598/large/wrapped_bitcoin_wbtc.png",
    "0x514910771af9ca656af840dff83e8264ecf986ca": "https://assets.coingecko.com/coins/images/877/large/chainlink-new-logo.png",
    "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984": "https://assets.coingecko.com/coins/images/12504/large/uni.jpg",
    "0x7fc66500c84a76ad7e9c93437bfc5ac33e2ddae9": "https://assets.coingecko.com/coins/images/12645/large/AAVE.png",
}

_BSC: Dict[str, str] = {
    "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d": "https://assets.coingecko.com/coins/images/6319/large/usdc.png",
    "0x55d398326f99059ff775485246999027b3197955": "https://assets.coingecko.com/coins/images/325/large/Tether.png",
    "0xe9e7cea3dedca5984780bafc599bd69add087d56": "https://assets.coingecko.com/coins/images/9576/large/BUSD.png",
    "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c": "https://assets.coingecko.com/coins/images/825/large/bnb-icon2_2x.png",
}

_POLYGON: Dict[str, str] = {
    "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359": "https://assets.coingecko.com/coins/images/6319/large/usdc.png",
    "0xc2132d05d31c914a87c6611c10748aeb04b58e8f": "https://assets.coingecko.com/coins/images/325/large/Tether.png",
    "0x0d500b1d8e8ef31e21c99d1db9a6444d3adf1270": "https://assets.coingecko.com/coins/images/4713/large/polygon.png",
    "0x7ceb23fd6bc0add59e62ac25578270cff1b9f619": "https://assets.coingecko.com/coins/images/2518/large/weth.png",
}

_BY_CHAIN: Dict[ChainId, Dict[str, str]] = {
    ChainId.ETHEREUM: _ETHEREUM,
    ChainId.BSC: _BSC,
    ChainId.POLYGON: _POLYGON,
}


def native_logo_uri(chain_id: ChainId) -> Optional[str]:
    return NATIVE_LOGO_URI.get(chain_id)


def token_logo_uri(chain_id: ChainId, address: str) -> Optional[str]:
    m = _BY_CHAIN.get(chain_id)
    if not m:
        return None
    return m.get(address.lower())
