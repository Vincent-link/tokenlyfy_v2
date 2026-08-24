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


# ---------------------------------------------------------------------------
# 意图识别专用轻量模型（默认通义千问 / DashScope OpenAI 兼容）
# 仅用于 classify_trading_intent 的 LLM 路径；正式回复仍走 flash / pro。
# ---------------------------------------------------------------------------

DEFAULT_INTENT_LLM_MODEL_ID = "qwen-turbo"
DEFAULT_INTENT_LLM_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"


def get_intent_llm_model_id() -> str:
    """意图分类模型；默认 qwen-turbo。"""
    return (os.getenv("INTENT_LLM_MODEL_ID") or DEFAULT_INTENT_LLM_MODEL_ID).strip()


def get_intent_llm_base_url() -> str:
    """意图分类 API 地址；默认 DashScope compatible-mode。"""
    return (os.getenv("INTENT_LLM_BASE_URL") or DEFAULT_INTENT_LLM_BASE_URL).strip()


def get_intent_llm_timeout() -> int:
    """意图分类超时（秒）；默认 15，避免拖慢聊天。"""
    try:
        return max(3, min(60, int(os.getenv("INTENT_LLM_TIMEOUT", "15"))))
    except ValueError:
        return 15


def get_intent_llm_api_key() -> str | None:
    """
    意图 LLM 密钥。
    优先 INTENT_LLM_API_KEY → DASHSCOPE_API_KEY；
    无 DashScope 密钥时不直接拿 DeepSeek 的 LLM_API_KEY 去打 DashScope
    （由 build_intent_llm 回退到 flash）。
    """
    for name in ("INTENT_LLM_API_KEY", "DASHSCOPE_API_KEY"):
        raw = (os.getenv(name) or "").strip()
        if raw and raw not in ("your-api-key-here", "your-dashscope-api-key"):
            return raw
    return None


def build_intent_llm():
    """
    构建仅用于意图分类的轻量 LLM。

    优先：Qwen（INTENT_LLM_* / DASHSCOPE_API_KEY + DashScope compatible API）
    回退：现有 DeepSeek flash（LLM_FAST_MODEL_ID / LLM_MODEL_ID + LLM_*）
    均不可用时抛出异常，由调用方 catch 后走规则/启发式。
    """
    from hello_agents.core.llm import HelloAgentsLLM

    timeout = get_intent_llm_timeout()

    # 1) 有 DashScope / 显式 INTENT 密钥 → 小 Qwen
    qwen_key = get_intent_llm_api_key()
    if qwen_key:
        return HelloAgentsLLM(
            model=get_intent_llm_model_id(),
            api_key=qwen_key,
            base_url=get_intent_llm_base_url(),
            provider="qwen",
            temperature=0.1,
            max_tokens=256,
            timeout=timeout,
        )

    # 2) 无 DashScope：回退 DeepSeek flash（或当前 LLM_* 快速模型）
    # 若用户把 INTENT_LLM_API_KEY 留空但写了 INTENT_LLM_BASE_URL=... 且只配了 LLM_API_KEY，
    # 仍用主 LLM 凭证，避免把 DeepSeek key 发到默认 DashScope 地址。
    llm_key = (os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if llm_key and llm_key not in ("your-api-key-here", "your-deepseek-api-key"):
        model = get_fast_model_id()
        base = (os.getenv("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        provider = "deepseek" if "deepseek.com" in base.lower() else None
        return HelloAgentsLLM(
            model=model,
            api_key=llm_key,
            base_url=base,
            provider=provider,
            temperature=0.1,
            max_tokens=256,
            timeout=timeout,
        )

    raise RuntimeError(
        "意图 LLM 未配置：请设置 INTENT_LLM_API_KEY / DASHSCOPE_API_KEY，"
        "或配置 LLM_API_KEY 以回退 DeepSeek flash"
    )
