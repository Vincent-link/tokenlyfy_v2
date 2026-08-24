"""多链 Fetcher 注册与聚合拉取"""

from __future__ import annotations

import os
from typing import List, Dict, Optional
from datetime import datetime

from .balance_types import (
    ChainId,
    ChainBalance,
    Connection,
    AggregatedBalance,
    NativeBalance,
    TokenBalance,
    parse_chain_id,
)
from .fetcher import ChainBalanceFetcher


def _connection_key(chain_id: ChainId, address: str) -> str:
    return f"{chain_id.value}:{address}"


class ChainFetcherRegistry:
    """按 ChainId 注册 Fetcher，支持多链多地址聚合拉取"""

    def __init__(self):
        self._fetchers: Dict[ChainId, ChainBalanceFetcher] = {}

    def register(self, fetcher: ChainBalanceFetcher) -> None:
        """注册某链的 Fetcher"""
        self._fetchers[fetcher.chain_id] = fetcher

    def get_fetcher(self, chain_id: ChainId) -> Optional[ChainBalanceFetcher]:
        """获取某链的 Fetcher"""
        return self._fetchers.get(chain_id)

    def fetch_all_chains(
        self,
        connections: List[Connection],
    ) -> AggregatedBalance:
        """
        对每条 connection 调用对应链的 Fetcher 拉取余额，聚合成 AggregatedBalance。
        单条失败记入 errors，不中断其余。
        """
        result = AggregatedBalance(connections=connections)
        for conn in connections:
            key = _connection_key(conn.chain_id, conn.address)
            fetcher = self.get_fetcher(conn.chain_id)
            if not fetcher:
                result.errors.append(f"未支持的链: {conn.chain_id.value}")
                continue
            try:
                balance = fetcher.fetch(conn.address)
                balance.fetched_at = datetime.utcnow().isoformat() + "Z"
                result.by_chain[key] = balance
            except Exception as e:
                result.errors.append(f"{conn.chain_id.value}:{conn.address} - {e}")
        return result


def create_default_registry() -> ChainFetcherRegistry:
    """
    创建默认 Registry，并注册当前环境配置的 Solana / EVM Fetcher。
    若某链 RPC 未配置，则该链 Fetcher 不注册。
    """
    from .solana_fetcher import SolanaBalanceFetcher
    from .evm_fetcher import EVMBalanceFetcher

    reg = ChainFetcherRegistry()

    solana_rpc = os.getenv("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"
    reg.register(SolanaBalanceFetcher(rpc_url=solana_rpc))

    for chain_id, env_key in [
        (ChainId.ETHEREUM, "ETHEREUM_RPC_URL"),
        (ChainId.BSC, "BSC_RPC_URL"),
        (ChainId.POLYGON, "POLYGON_RPC_URL"),
    ]:
        rpc = os.getenv(env_key)
        if rpc:
            reg.register(EVMBalanceFetcher(chain_id=chain_id, rpc_url=rpc))

    return reg
