"""交易助手配置：支持链列表、RPC、确认策略等"""

from __future__ import annotations

import os
from typing import List

from hello_agents.wallet import ChainId, parse_chain_id


# 默认支持的链（与 wallet 一致）
DEFAULT_CHAIN_IDS: List[str] = [
    ChainId.SOLANA.value,
    ChainId.ETHEREUM.value,
    ChainId.BSC.value,
    ChainId.POLYGON.value,
]


def get_enabled_chain_ids() -> List[str]:
    """从环境变量或默认值返回启用的链 ID 列表"""
    raw = os.getenv("TRADING_ENABLED_CHAINS", "")
    if raw:
        return [s.strip() for s in raw.split(",") if s.strip()]
    return DEFAULT_CHAIN_IDS.copy()


def get_confirm_before_tx() -> bool:
    """是否在交易类操作前二次确认（默认 True）"""
    v = os.getenv("TRADING_CONFIRM_BEFORE_TX", "1").lower()
    return v in ("1", "true", "yes")


def get_max_turns() -> int:
    """Tool-Use 最大轮数"""
    try:
        return max(1, min(15, int(os.getenv("TRADING_MAX_TURNS", "10"))))
    except ValueError:
        return 10
