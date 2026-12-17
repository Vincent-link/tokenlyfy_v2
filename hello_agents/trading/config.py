"""交易助手配置：支持链列表、RPC、确认策略等"""

from __future__ import annotations

import os
from typing import Any, Dict, List
from urllib.parse import urlsplit

from hello_agents.core.providers import (
    BAILIAN_HOSTS as _BAILIAN_HOSTS,
    GEMINI_OPENAI_HOSTS as _GEMINI_OPENAI_HOSTS,
    OFFICIAL_KEY_REUSE_HOSTS as _OFFICIAL_KEY_REUSE_HOSTS,
    gemini_thinking_effort,
    is_gemini_target,
    low_latency_thinking_kwargs,
    supports_dashscope_thinking_toggle,
)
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
        return max(2, min(15, int(os.getenv("TRADING_MAX_TURNS", "10"))))
    except ValueError:
        return 10


def get_reasoning_max_turns() -> int:
    """复杂意图使用推理模型时的 Tool-Use 最大轮数（可略高）"""
    try:
        return max(2, min(20, int(os.getenv("TRADING_REASONING_MAX_TURNS", "12"))))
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
DEFAULT_GEMINI_INTENT_LLM_MODEL_ID = "gemini-3.5-flash-lite"
DEFAULT_INTENT_LLM_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
_INTENT_KEY_PLACEHOLDERS = {
    "your-api-key-here",
    "your-dashscope-api-key",
    "your-deepseek-api-key",
    "your-gemini-api-key",
    "replace-me",
}


def is_gemini_endpoint(base_url: str | None = None, model: str | None = None) -> bool:
    """Return True when the target base_url or model points at Google Gemini."""
    return is_gemini_target(base_url=base_url, model=model)


def strip_json_code_fence(raw: str) -> str:
    """Strip optional leading/trailing markdown code fences around JSON payloads."""
    text = raw.strip()
    if text.startswith("```") and text.endswith("```"):
        newline = text.find("\n")
        if newline != -1:
            inner = text[newline + 1 : -3].strip()
            if inner:
                return inner
        else:
            inner = text[3:-3].strip()
            if inner.lower().startswith("json"):
                inner = inner[4:].strip()
            return inner
    return text


def get_intent_llm_model_id() -> str:
    """意图与结构提取模型；Gemini 默认 gemini-3.5-flash-lite，百炼默认 qwen3.8-flash。"""
    explicit = (os.getenv("INTENT_LLM_MODEL_ID") or "").strip()
    if explicit:
        return explicit
    try:
        host = (urlsplit(get_intent_llm_base_url()).hostname or "").lower()
    except ValueError:
        host = ""
    if host in _GEMINI_OPENAI_HOSTS:
        return DEFAULT_GEMINI_INTENT_LLM_MODEL_ID
    return DEFAULT_INTENT_LLM_MODEL_ID


def get_intent_llm_base_url() -> str:
    """显式地址优先；主模型的官方 DashScope / Gemini 地址也可直接复用。"""
    explicit = (os.getenv("INTENT_LLM_BASE_URL") or "").strip()
    if explicit:
        return explicit
    main_base = (os.getenv("LLM_BASE_URL") or "").strip()
    try:
        if (urlsplit(main_base).hostname or "").lower() in _OFFICIAL_KEY_REUSE_HOSTS:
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
    """仅向官方地址复用对应密钥；自定义代理必须显式提供密钥。"""
    try:
        host = (urlsplit(get_intent_llm_base_url()).hostname or "").lower()
        main_host = (urlsplit((os.getenv("LLM_BASE_URL") or "").strip()).hostname or "").lower()
    except ValueError:
        return None
    names = ["INTENT_LLM_API_KEY"]
    if host in _BAILIAN_HOSTS:
        names.append("DASHSCOPE_API_KEY")
    elif host in _GEMINI_OPENAI_HOSTS:
        names.extend(["GOOGLE_API_KEY", "GEMINI_API_KEY"])
    if host in _OFFICIAL_KEY_REUSE_HOSTS and host == main_host:
        names.append("LLM_API_KEY")
    for name in names:
        raw = (os.getenv(name) or "").strip()
        if raw and raw.lower() not in _INTENT_KEY_PLACEHOLDERS:
            return raw
    return None


def build_intent_llm(*, max_retries: int | None = None):
    """构建轻量结构提取器（默认百炼 Qwen Flash，兼容 Gemini 及其他 OpenAI 协议服务）。"""
    from hello_agents.core.llm import HelloAgentsLLM

    base_url = get_intent_llm_base_url()
    parsed = urlsplit(base_url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("意图 LLM 需要有效的 HTTPS API 地址")
    api_key = get_intent_llm_api_key()
    if api_key:
        host = parsed.hostname.lower()
        if host in _BAILIAN_HOSTS:
            provider = "qwen"
        elif host in _GEMINI_OPENAI_HOSTS:
            provider = "gemini"
        else:
            provider = "auto"
        model_id = get_intent_llm_model_id()
        temperature = None if is_gemini_endpoint(base_url, model_id) else 0
        llm_kwargs: Dict[str, Any] = {
            "model": model_id,
            "api_key": api_key,
            "base_url": base_url,
            "provider": provider,
            "temperature": temperature,
            "max_tokens": 1400,
            "timeout": get_intent_llm_timeout(),
        }
        if max_retries is not None:
            llm_kwargs["max_retries"] = max_retries
        return HelloAgentsLLM(**llm_kwargs)
    raise RuntimeError(
        "意图 LLM 未配置：请设置 INTENT_LLM_API_KEY / DASHSCOPE_API_KEY / GOOGLE_API_KEY / GEMINI_API_KEY，"
        "或复用同一官方 DashScope / Gemini 地址的 LLM_API_KEY"
    )
