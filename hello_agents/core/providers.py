"""Single source of truth for LLM provider discovery, capabilities, and pooled async clients."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import os
import threading
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit
import weakref

from openai import AsyncOpenAI

_REAL_ASYNC_OPENAI = AsyncOpenAI

BAILIAN_HOSTS = frozenset(
    {
        "dashscope.aliyuncs.com",
        "dashscope-intl.aliyuncs.com",
        "dashscope-us.aliyuncs.com",
    }
)
GEMINI_OPENAI_HOSTS = frozenset({"generativelanguage.googleapis.com"})
OFFICIAL_KEY_REUSE_HOSTS = BAILIAN_HOSTS | GEMINI_OPENAI_HOSTS


@dataclass(frozen=True)
class ProviderSpec:
    """Declarative metadata and protocol rules for one OpenAI-compatible provider."""

    name: str
    display_name: str
    preferred_key: str
    host_markers: tuple[str, ...]
    env_keys: tuple[str, ...]
    default_base_url: str
    default_model: str
    host_env_key: str | None = None
    fallback_api_key: str | None = None
    is_gemini: bool = False
    supports_temperature: bool = True
    supports_dashscope_thinking: bool = False
    default_intent_model: str | None = None


PROVIDER_SPECS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        name="openai",
        display_name="OpenAI",
        preferred_key="OPENAI_API_KEY",
        host_markers=("api.openai.com",),
        env_keys=("OPENAI_API_KEY",),
        default_base_url="https://api.openai.com/v1",
        default_model="gpt-3.5-turbo",
    ),
    ProviderSpec(
        name="deepseek",
        display_name="DeepSeek",
        preferred_key="DEEPSEEK_API_KEY",
        host_markers=("api.deepseek.com",),
        env_keys=("DEEPSEEK_API_KEY",),
        default_base_url="https://api.deepseek.com",
        default_model="deepseek-v4-flash",
    ),
    ProviderSpec(
        name="qwen",
        display_name="阿里云百炼",
        preferred_key="DASHSCOPE_API_KEY",
        host_markers=("dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com"),
        env_keys=("DASHSCOPE_API_KEY",),
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        supports_dashscope_thinking=True,
        default_intent_model="qwen3.8-flash",
    ),
    ProviderSpec(
        name="gemini",
        display_name="Google Gemini",
        preferred_key="GEMINI_API_KEY",
        host_markers=("generativelanguage.googleapis.com",),
        env_keys=("GOOGLE_API_KEY", "GEMINI_API_KEY"),
        default_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        default_model="gemini-4-hydrogen",
        is_gemini=True,
        supports_temperature=False,
        default_intent_model="gemini-3.5-flash-lite",
    ),
    ProviderSpec(
        name="modelscope",
        display_name="ModelScope",
        preferred_key="MODELSCOPE_API_KEY",
        host_markers=("api-inference.modelscope.cn",),
        env_keys=("MODELSCOPE_API_KEY",),
        default_base_url="https://api-inference.modelscope.cn/v1/",
        default_model="Qwen/Qwen2.5-72B-Instruct",
    ),
    ProviderSpec(
        name="kimi",
        display_name="Kimi",
        preferred_key="KIMI_API_KEY",
        host_markers=("api.moonshot.cn", "api.kimi.com"),
        env_keys=("KIMI_API_KEY", "MOONSHOT_API_KEY"),
        default_base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
    ),
    ProviderSpec(
        name="zhipu",
        display_name="智谱",
        preferred_key="ZHIPU_API_KEY",
        host_markers=("open.bigmodel.cn",),
        env_keys=("ZHIPU_API_KEY", "GLM_API_KEY"),
        default_base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4",
    ),
    ProviderSpec(
        name="ollama",
        display_name="Ollama",
        preferred_key="OLLAMA_API_KEY",
        host_markers=(":11434", "ollama"),
        env_keys=("OLLAMA_API_KEY",),
        host_env_key="OLLAMA_HOST",
        default_base_url="http://localhost:11434/v1",
        default_model="llama3.2",
        fallback_api_key="ollama",
    ),
    ProviderSpec(
        name="vllm",
        display_name="vLLM",
        preferred_key="VLLM_API_KEY",
        host_markers=("vllm",),
        env_keys=("VLLM_API_KEY",),
        host_env_key="VLLM_HOST",
        default_base_url="http://localhost:8000/v1",
        default_model="meta-llama/Llama-2-7b-chat-hf",
        fallback_api_key="vllm",
    ),
    ProviderSpec(
        name="local",
        display_name="Local",
        preferred_key="LLM_API_KEY",
        host_markers=(":8080", ":7860", ":5000"),
        env_keys=(),
        default_base_url="http://localhost:8000/v1",
        default_model="local-model",
        fallback_api_key="local",
    ),
)

SPEC_BY_NAME: Dict[str, ProviderSpec] = {spec.name: spec for spec in PROVIDER_SPECS}


def is_gemini_target(
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> bool:
    """Return True when the target provider, URL, or model resolves to Google Gemini."""
    if (provider or "").strip().lower() in {"gemini", "google"}:
        return True
    raw_url = (base_url or "").strip()
    if raw_url:
        try:
            host = (urlsplit(raw_url).hostname or "").lower()
        except ValueError:
            host = ""
        if host in GEMINI_OPENAI_HOSTS or "generativelanguage.googleapis.com" in raw_url.lower():
            return True
    return "gemini" in (model or "").lower()


def supports_dashscope_thinking_toggle(base_url: Optional[str]) -> bool:
    """Only DashScope / Bailian OpenAI-compatible endpoints accept extra_body.enable_thinking."""
    if not base_url:
        return True
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return False
    return host in BAILIAN_HOSTS


def gemini_thinking_effort(model: Optional[str], *, enable_thinking: bool) -> str:
    """Choose a valid Gemini reasoning_effort value for the given model and mode."""
    if enable_thinking:
        return "high"
    low_model = (model or "").strip().lower()
    if "2.5-flash" in low_model:
        return "none"
    if "3.8-flash" not in low_model and any(
        tok in low_model
        for tok in (
            "flash-lite",
            "3.6-flash",
            "3.5-flash",
            "3-flash",
            "3.0-flash",
            "3.1-flash",
        )
    ):
        return "minimal"
    return "low"


def low_latency_thinking_kwargs(
    base_url: Optional[str], model: Optional[str]
) -> Dict[str, Any]:
    """Return provider-specific parameters that minimize thinking overhead on extractors."""
    if is_gemini_target(base_url=base_url, model=model):
        return {"reasoning_effort": gemini_thinking_effort(model, enable_thinking=False)}
    if supports_dashscope_thinking_toggle(base_url):
        return {"extra_body": {"enable_thinking": False}}
    return {}


def provider_thinking_kwargs(
    *,
    provider: str = "",
    model: str = "",
    base_url: str = "",
    enable_thinking: bool = False,
    qwen_thinking_budget: int = 4096,
) -> Dict[str, Any]:
    """Build explicit per-provider thinking parameters for primary chat inference."""
    prov = (provider or "").strip().lower()
    low_model = (model or "").strip().lower()
    low_url = (base_url or "").strip().lower()

    if prov == "deepseek" or "deepseek" in low_model:
        if not enable_thinking:
            return {}
        return {
            "extra_body": {
                "thinking": {"type": "enabled"},
                "reasoning_effort": "high",
            }
        }

    if (
        prov == "qwen" or "dashscope" in low_url or low_model.startswith("qwen")
    ) and supports_dashscope_thinking_toggle(base_url):
        if not enable_thinking:
            return {"extra_body": {"enable_thinking": False}}
        extra: Dict[str, Any] = {"enable_thinking": True}
        if qwen_thinking_budget > 0:
            extra["thinking_budget"] = qwen_thinking_budget
        return {"extra_body": extra}

    if is_gemini_target(provider=prov, base_url=base_url, model=low_model):
        return {
            "reasoning_effort": gemini_thinking_effort(
                low_model, enable_thinking=enable_thinking
            )
        }

    return {}


def configured_llm_provider_for_url(
    base_url: str | None,
) -> tuple[str, str, tuple[str, ...]]:
    """Return provider label, preferred key name, and key lookup order for a base URL."""
    base = (base_url or "").lower()
    for spec in PROVIDER_SPECS:
        if spec.fallback_api_key is not None:
            continue
        if any(marker in base for marker in spec.host_markers):
            keys = tuple(dict.fromkeys((*spec.env_keys, "LLM_API_KEY")))
            return spec.display_name, spec.preferred_key, keys
    return "当前模型服务", "LLM_API_KEY", ("LLM_API_KEY",)


def detect_provider(
    api_key: Optional[str],
    base_url: Optional[str],
    env: Mapping[str, str] | None = None,
) -> str:
    """Detect provider name from explicit/env base_url, provider env keys, or key prefix."""
    source = os.environ if env is None else env
    effective_url = (base_url or source.get("LLM_BASE_URL") or "").strip()
    effective_key = (api_key or source.get("LLM_API_KEY") or "").strip()

    if effective_url:
        lowered = effective_url.lower()
        for spec in PROVIDER_SPECS:
            if spec.fallback_api_key is not None:
                continue
            if any(marker in lowered for marker in spec.host_markers):
                return spec.name
        if "localhost" in lowered or "127.0.0.1" in lowered:
            if ":11434" in lowered or "ollama" in lowered or effective_key.lower() == "ollama":
                return "ollama"
            if (":8000" in lowered and "vllm" in lowered) or effective_key.lower() == "vllm":
                return "vllm"
            return "local"
        if any(port in lowered for port in (":8080", ":7860", ":5000")):
            return "local"
        return "custom"

    for spec in PROVIDER_SPECS:
        if any(source.get(key) for key in spec.env_keys):
            return spec.name
        if spec.host_env_key and source.get(spec.host_env_key):
            return spec.name

    if effective_key:
        key_lower = effective_key.lower()
        if effective_key.startswith(("AIza", "AQ.")):
            return "gemini"
        if effective_key.startswith("ms-"):
            return "modelscope"
        if key_lower in {"ollama", "vllm", "local"}:
            return key_lower
        if not (effective_key.startswith("sk-") and len(effective_key) > 50):
            if effective_key.endswith(".") or "." in effective_key[-20:]:
                return "zhipu"

    return "auto"


def resolve_provider_credentials(
    provider: str,
    api_key: Optional[str],
    base_url: Optional[str],
    env: Mapping[str, str] | None = None,
) -> tuple[Optional[str], Optional[str]]:
    """Resolve API key and base URL for a detected provider."""
    source = os.environ if env is None else env
    spec = SPEC_BY_NAME.get(provider)
    if spec is None:
        return api_key or source.get("LLM_API_KEY"), base_url or source.get("LLM_BASE_URL")

    resolved_key = api_key
    if not resolved_key:
        for env_name in spec.env_keys:
            candidate = source.get(env_name)
            if candidate:
                resolved_key = candidate
                break
    if not resolved_key:
        resolved_key = source.get("LLM_API_KEY") or spec.fallback_api_key

    resolved_url = base_url
    if not resolved_url and spec.host_env_key:
        resolved_url = source.get(spec.host_env_key)
    if not resolved_url:
        resolved_url = source.get("LLM_BASE_URL") or spec.default_base_url
    return resolved_key, resolved_url


def default_model_for_provider(
    provider: str,
    explicit_model: str = "",
    base_url: Optional[str] = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve default fallback model ID for a provider."""
    source = os.environ if env is None else env
    spec = SPEC_BY_NAME.get(provider)
    if spec is not None:
        return spec.default_model
    if provider == "custom":
        return explicit_model or "gpt-3.5-turbo"
    lowered_url = (base_url or source.get("LLM_BASE_URL") or "").lower()
    for candidate in PROVIDER_SPECS:
        if any(marker in lowered_url for marker in candidate.host_markers):
            return candidate.default_model
    if "localhost" in lowered_url or "127.0.0.1" in lowered_url:
        return "local-model"
    return "gpt-3.5-turbo"


_PoolKey = tuple[int, str, str, float, int, Any]
_MAX_POOLED_CLIENTS = 32
_ASYNC_POOL: Dict[_PoolKey, tuple[weakref.ref[asyncio.AbstractEventLoop] | None, AsyncOpenAI]] = {}
_ASYNC_POOL_LOCK = threading.Lock()


def _prune_async_pool_locked() -> None:
    stale_keys: list[_PoolKey] = []
    for key, (loop_ref, client) in _ASYNC_POOL.items():
        loop = loop_ref() if loop_ref is not None else None
        if loop_ref is not None and (loop is None or loop.is_closed()):
            stale_keys.append(key)
            continue
        httpx_client = getattr(client, "_client", None)
        if getattr(httpx_client, "is_closed", False):
            stale_keys.append(key)
    for key in stale_keys:
        _ASYNC_POOL.pop(key, None)


def get_pooled_async_openai(
    *,
    api_key: str,
    base_url: str,
    timeout: float = 60.0,
    max_retries: int = 1,
    client_cls: Any = _REAL_ASYNC_OPENAI,
) -> AsyncOpenAI:
    """Return a shared AsyncOpenAI client bound to the active running event loop."""
    try:
        current_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    key: _PoolKey = (
        id(current_loop) if current_loop is not None else 0,
        (base_url or "").strip().rstrip("/"),
        sha256((api_key or "").encode("utf-8")).hexdigest(),
        float(timeout),
        int(max_retries),
        client_cls,
    )
    with _ASYNC_POOL_LOCK:
        _prune_async_pool_locked()
        entry = _ASYNC_POOL.get(key)
        if entry is not None:
            return entry[1]
        while len(_ASYNC_POOL) >= _MAX_POOLED_CLIENTS:
            oldest = next(iter(_ASYNC_POOL))
            _ASYNC_POOL.pop(oldest, None)
        client = client_cls(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
        )
        loop_ref = weakref.ref(current_loop) if current_loop is not None else None
        _ASYNC_POOL[key] = (loop_ref, client)
        return client


async def aclose_provider_pools() -> None:
    """Close and evict all pooled AsyncOpenAI clients across the process."""
    with _ASYNC_POOL_LOCK:
        entries = list(_ASYNC_POOL.values())
        _ASYNC_POOL.clear()
    for _loop_ref, client in entries:
        try:
            await client.close()
        except Exception:
            pass
