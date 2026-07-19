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


def get_reasoning_max_turns() -> int:
    """复杂意图使用推理模型时的 Tool-Use 最大轮数（可略高）"""
    try:
        return max(1, min(20, int(os.getenv("TRADING_REASONING_MAX_TURNS", "12"))))
    except ValueError:
        return 12


def get_fast_model_id() -> str | None:
    """简单意图模型；空则用 LLM_MODEL_ID。"""
    return (os.getenv("LLM_FAST_MODEL_ID") or os.getenv("LLM_MODEL_ID") or "").strip() or None


def get_reasoning_model_id() -> str | None:
    """
    复杂意图推理模型。
    优先 LLM_REASONING_MODEL_ID；未配置时回退 LLM_MODEL_ID（仍可走更长推理 prompt）。
    """
    return (
        os.getenv("LLM_REASONING_MODEL_ID")
        or os.getenv("LLM_MODEL_ID")
        or ""
    ).strip() or None


def reasoning_model_configured() -> bool:
    """是否单独配置了与默认不同的推理模型。"""
    fast = (os.getenv("LLM_MODEL_ID") or "").strip()
    reason = (os.getenv("LLM_REASONING_MODEL_ID") or "").strip()
    return bool(reason and reason != fast)
