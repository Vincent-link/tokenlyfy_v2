"""链上余额拉取抽象接口"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .balance_types import ChainBalance, ChainId


class ChainBalanceFetcher(ABC):
    """单链余额拉取器：根据地址返回该链上的原生+代币余额"""

    @property
    @abstractmethod
    def chain_id(self) -> ChainId:
        """支持的链"""
        pass

    @abstractmethod
    def fetch(self, address: str) -> ChainBalance:
        """
        拉取该地址在本链上的余额。
        若 RPC 失败可抛异常或返回空余额，由调用方统一处理。
        """
        pass
