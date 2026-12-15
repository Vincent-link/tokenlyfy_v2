"""交易助手配置：支持链列表、RPC、确认策略等"""

from __future__ import annotations

import os
from typing import List
from urllib.parse import urlsplit

from hello_agents.wallet import ChainId, parse_chain_id


# 默认支持的链（当前仅支持 Solana）
DEFAULT_CHAIN_IDS: List[str] = [
    ChainId.SOLANA.value,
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


def get_tool_timeout_seconds() -> float:
    """单次链上工具的总截止时间；避免串行 RPC/重试拖死整轮聊天。"""
    try:
        return max(2.0, min(120.0, float(os.getenv("TRADING_TOOL_TIMEOUT_SECONDS", "15"))))
    except ValueError:
        return 15.0


def get_qwen_thinking_budget() -> int:
    """Qwen 复杂推理模式的思考 Token 上限（默认 4096；设为 0 表示不显式传上限）。"""
    try:
        return max(0, min(32_768, int(os.getenv("LLM_QWEN_THINKING_BUDGET", "4096"))))
    except ValueError:
        return 4096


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
# 意图与文本结构提取专用 Flash 模型；正式回复仍走 flash / pro。
# ---------------------------------------------------------------------------

DEFAULT_INTENT_LLM_MODEL_ID = "qwen3.8-flash"
DEFAULT_INTENT_LLM_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
_BAILIAN_HOSTS = {
    "dashscope.aliyuncs.com",
    "dashscope-intl.aliyuncs.com",
    "dashscope-us.aliyuncs.com",
}


def get_intent_llm_model_id() -> str:
    """意图与结构提取模型；默认 qwen3.8-flash。"""
    return (os.getenv("INTENT_LLM_MODEL_ID") or "").strip() or DEFAULT_INTENT_LLM_MODEL_ID


def get_intent_llm_base_url() -> str:
    """显式地址优先；主模型的官方 DashScope 区域也可直接复用。"""
    explicit = (os.getenv("INTENT_LLM_BASE_URL") or "").strip()
    if explicit:
        return explicit
    main_base = (os.getenv("LLM_BASE_URL") or "").strip()
    try:
        if urlsplit(main_base).hostname in _BAILIAN_HOSTS:
            return main_base
    except ValueError:
        pass
    return DEFAULT_INTENT_LLM_BASE_URL


def get_intent_llm_timeout() -> int:
    """意图分类超时（秒）；默认 15，避免拖慢聊天。"""
    try:
        return max(3, min(60, int(os.getenv("INTENT_LLM_TIMEOUT", "15"))))
    except ValueError:
        return 15


def get_intent_llm_api_key() -> str | None:
    """仅向官方地址复用 DashScope 密钥；自定义代理必须显式提供密钥。"""
    try:
        host = urlsplit(get_intent_llm_base_url()).hostname
        main_host = urlsplit((os.getenv("LLM_BASE_URL") or "").strip()).hostname
    except ValueError:
        return None
    names = ["INTENT_LLM_API_KEY"]
    if host in _BAILIAN_HOSTS:
        names.append("DASHSCOPE_API_KEY")
        if host == main_host:
            names.append("LLM_API_KEY")
    for name in names:
        raw = (os.getenv(name) or "").strip()
        if raw and raw not in ("your-api-key-here", "your-dashscope-api-key", "your-deepseek-api-key"):
            return raw
    return None


def build_intent_llm():
    """构建 Qwen Flash 结构提取器；未配置时交由调用方安全降级。"""
    from hello_agents.core.llm import HelloAgentsLLM

    base_url = get_intent_llm_base_url()
    parsed = urlsplit(base_url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("意图 LLM 需要有效的 HTTPS API 地址")
    qwen_key = get_intent_llm_api_key()
    if qwen_key:
        return HelloAgentsLLM(
            model=get_intent_llm_model_id(),
            api_key=qwen_key,
            base_url=base_url,
            provider="qwen",
            temperature=0,
            max_tokens=1400,
            timeout=get_intent_llm_timeout(),
        )
    raise RuntimeError(
        "意图 LLM 未配置：请设置 INTENT_LLM_API_KEY / DASHSCOPE_API_KEY，"
        "或复用同一官方 DashScope 地址的 LLM_API_KEY"
    )
