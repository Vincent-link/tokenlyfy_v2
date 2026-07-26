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


_DEEPSEEK_MODEL_ALIASES = {
    "deepseek-chat": "deepseek-v4-flash",
    "deepseek-reasoner": "deepseek-v4-pro",
}


def _normalize_deepseek_model(model: str | None) -> str | None:
    if not model:
        return model
    return _DEEPSEEK_MODEL_ALIASES.get(model.strip(), model.strip())


def get_fast_model_id() -> str | None:
    """简单意图模型；空则用 LLM_MODEL_ID。旧 deepseek-chat 自动映射为 v4-flash。"""
    raw = (os.getenv("LLM_FAST_MODEL_ID") or os.getenv("LLM_MODEL_ID") or "").strip() or None
    return _normalize_deepseek_model(raw)


def _is_deepseek_env() -> bool:
    if (os.getenv("DEEPSEEK_API_KEY") or "").strip():
        return True
    base = (os.getenv("LLM_BASE_URL") or "").lower()
    return "deepseek.com" in base


def get_reasoning_model_id() -> str | None:
    """
    复杂意图推理模型。
    优先 LLM_REASONING_MODEL_ID；
    DeepSeek 未显式配置时默认 deepseek-v4-pro；
    其它环境回退 LLM_MODEL_ID。
    旧 deepseek-reasoner / deepseek-chat 会映射到 V4。
    """
    explicit = (os.getenv("LLM_REASONING_MODEL_ID") or "").strip()
    if explicit:
        return _normalize_deepseek_model(explicit)
    if _is_deepseek_env():
        return "deepseek-v4-pro"
    return _normalize_deepseek_model((os.getenv("LLM_MODEL_ID") or "").strip() or None)


def reasoning_model_configured() -> bool:
    """是否单独配置了与默认不同的推理模型。"""
    fast = get_fast_model_id() or ""
    reason = get_reasoning_model_id() or ""
    return bool(reason and reason != fast)
