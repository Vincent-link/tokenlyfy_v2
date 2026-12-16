"""Clean-room OpenAI-compatible LLM transport client for Noa (sync & native async)."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
import logging
import os
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, Iterator, Literal, Optional, Sequence

from openai import AsyncOpenAI, OpenAI

from .deepseek_env import normalize_deepseek_model
from .exceptions import HelloAgentsException

logger = logging.getLogger(__name__)

SUPPORTED_PROVIDERS = Literal[
    "openai",
    "deepseek",
    "qwen",
    "modelscope",
    "kimi",
    "zhipu",
    "ollama",
    "vllm",
    "local",
    "auto",
    "custom",
]


@dataclass(frozen=True)
class _ProviderSpec:
    name: str
    host_markers: tuple[str, ...]
    env_keys: tuple[str, ...]
    default_base_url: str
    default_model: str
    host_env_key: str | None = None
    fallback_api_key: str | None = None


_PROVIDER_SPECS: tuple[_ProviderSpec, ...] = (
    _ProviderSpec(
        name="openai",
        host_markers=("api.openai.com",),
        env_keys=("OPENAI_API_KEY",),
        default_base_url="https://api.openai.com/v1",
        default_model="gpt-3.5-turbo",
    ),
    _ProviderSpec(
        name="deepseek",
        host_markers=("api.deepseek.com",),
        env_keys=("DEEPSEEK_API_KEY",),
        default_base_url="https://api.deepseek.com",
        default_model="deepseek-v4-flash",
    ),
    _ProviderSpec(
        name="qwen",
        host_markers=("dashscope.aliyuncs.com",),
        env_keys=("DASHSCOPE_API_KEY",),
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
    ),
    _ProviderSpec(
        name="modelscope",
        host_markers=("api-inference.modelscope.cn",),
        env_keys=("MODELSCOPE_API_KEY",),
        default_base_url="https://api-inference.modelscope.cn/v1/",
        default_model="Qwen/Qwen2.5-72B-Instruct",
    ),
    _ProviderSpec(
        name="kimi",
        host_markers=("api.moonshot.cn",),
        env_keys=("KIMI_API_KEY", "MOONSHOT_API_KEY"),
        default_base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
    ),
    _ProviderSpec(
        name="zhipu",
        host_markers=("open.bigmodel.cn",),
        env_keys=("ZHIPU_API_KEY", "GLM_API_KEY"),
        default_base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4",
    ),
    _ProviderSpec(
        name="ollama",
        host_markers=(":11434", "ollama"),
        env_keys=("OLLAMA_API_KEY",),
        host_env_key="OLLAMA_HOST",
        default_base_url="http://localhost:11434/v1",
        default_model="llama3.2",
        fallback_api_key="ollama",
    ),
    _ProviderSpec(
        name="vllm",
        host_markers=("vllm",),
        env_keys=("VLLM_API_KEY",),
        host_env_key="VLLM_HOST",
        default_base_url="http://localhost:8000/v1",
        default_model="meta-llama/Llama-2-7b-chat-hf",
        fallback_api_key="vllm",
    ),
    _ProviderSpec(
        name="local",
        host_markers=(":8080", ":7860", ":5000"),
        env_keys=(),
        default_base_url="http://localhost:8000/v1",
        default_model="local-model",
        fallback_api_key="local",
    ),
)

_SPEC_BY_NAME: Dict[str, _ProviderSpec] = {spec.name: spec for spec in _PROVIDER_SPECS}


def _safe_provider_failure(exc: Exception, *, streaming: bool = False) -> HelloAgentsException:
    """Map upstream transport errors to sanitized categories without leaking URLs or bodies."""
    raw = str(exc).lower()
    if any(marker in raw for marker in ("401", "403", "api key", "apikey", "unauthorized", "authentication")):
        category = "authentication failed"
    elif any(marker in raw for marker in ("429", "rate limit", "quota", "insufficient balance")):
        category = "quota or rate limit"
    elif any(marker in raw for marker in ("timeout", "timed out")):
        category = "request timeout"
    else:
        category = "provider unavailable"
    operation = "LLM流式调用失败" if streaming else "LLM调用失败"
    return HelloAgentsException(f"{operation}: {category}")


def _accumulate_delta(
    chunk: Any,
    content_parts: list[str],
    reasoning_parts: list[str],
    tool_parts: Dict[int, Dict[str, str]],
) -> tuple[str | None, str | None]:
    choices = list(getattr(chunk, "choices", None) or [])
    if not choices:
        return None, None
    delta = getattr(choices[0], "delta", None)
    if delta is None:
        return None, None

    emitted_content: str | None = None
    emitted_reasoning: str | None = None

    content = getattr(delta, "content", None)
    if isinstance(content, str) and content:
        content_parts.append(content)
        emitted_content = content

    reasoning = getattr(delta, "reasoning_content", None)
    if isinstance(reasoning, str) and reasoning:
        reasoning_parts.append(reasoning)
        emitted_reasoning = reasoning

    for fallback_index, call_delta in enumerate(
        list(getattr(delta, "tool_calls", None) or [])
    ):
        index = getattr(call_delta, "index", None)
        if not isinstance(index, int):
            index = fallback_index
        slot = tool_parts.setdefault(
            index,
            {"id": "", "type": "function", "name": "", "arguments": ""},
        )
        call_id = getattr(call_delta, "id", None)
        if isinstance(call_id, str) and call_id:
            slot["id"] = call_id
        call_type = getattr(call_delta, "type", None)
        if isinstance(call_type, str) and call_type:
            slot["type"] = call_type
        function = getattr(call_delta, "function", None)
        if function is not None:
            name = getattr(function, "name", None)
            arguments = getattr(function, "arguments", None)
            if isinstance(name, str) and name:
                slot["name"] += name
            if isinstance(arguments, str) and arguments:
                slot["arguments"] += arguments

    return emitted_content, emitted_reasoning


def _finalize_stream_message(
    content_parts: list[str],
    reasoning_parts: list[str],
    tool_parts: Dict[int, Dict[str, str]],
) -> SimpleNamespace:
    tool_calls = [
        SimpleNamespace(
            id=slot["id"] or f"call_{index}",
            type=slot["type"] or "function",
            function=SimpleNamespace(
                name=slot["name"],
                arguments=slot["arguments"],
            ),
        )
        for index, slot in sorted(tool_parts.items())
    ]
    return SimpleNamespace(
        content="".join(content_parts),
        reasoning_content="".join(reasoning_parts),
        tool_calls=tool_calls,
    )


class NoaLLMClient:
    """OpenAI-compatible LLM client supporting both synchronous and async execution."""

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        provider: Optional[SUPPORTED_PROVIDERS] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        timeout: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        self.model = model or os.getenv("LLM_MODEL_ID") or ""
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout or int(os.getenv("LLM_TIMEOUT", "60"))
        self.kwargs = kwargs

        requested = (provider or "").strip().lower() if provider else None
        if not requested or requested == "auto":
            self.provider: str = self._detect_provider(api_key, base_url)
        else:
            self.provider = requested
        self.api_key: Optional[str]
        self.base_url: Optional[str]
        if self.provider == "custom":
            self.api_key = api_key or os.getenv("LLM_API_KEY")
            self.base_url = base_url or os.getenv("LLM_BASE_URL")
        else:
            self.api_key, self.base_url = self._resolve_credentials(api_key, base_url)

        if not self.model:
            self.model = self._default_model()
        self.model = normalize_deepseek_model(self.model) or self.model

        if not self.api_key or not self.base_url:
            raise HelloAgentsException("API密钥和服务地址必须被提供或在.env文件中定义。")

        self._client: OpenAI = self._create_client()
        self._async_client: AsyncOpenAI | None = None

    def _detect_provider(self, api_key: Optional[str], base_url: Optional[str]) -> str:
        effective_url = (base_url or os.getenv("LLM_BASE_URL") or "").strip()
        effective_key = (api_key or os.getenv("LLM_API_KEY") or "").strip()

        if effective_url:
            lowered = effective_url.lower()
            for spec in _PROVIDER_SPECS[:6]:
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

        for spec in _PROVIDER_SPECS:
            if any(os.getenv(key) for key in spec.env_keys):
                return spec.name
            if spec.host_env_key and os.getenv(spec.host_env_key):
                return spec.name

        if effective_key:
            key_lower = effective_key.lower()
            if effective_key.startswith("ms-"):
                return "modelscope"
            if key_lower in {"ollama", "vllm", "local"}:
                return key_lower
            if not (effective_key.startswith("sk-") and len(effective_key) > 50):
                if effective_key.endswith(".") or "." in effective_key[-20:]:
                    return "zhipu"

        return "auto"

    def _resolve_credentials(
        self, api_key: Optional[str], base_url: Optional[str]
    ) -> tuple[Optional[str], Optional[str]]:
        spec = _SPEC_BY_NAME.get(self.provider)
        if spec is None:
            return api_key or os.getenv("LLM_API_KEY"), base_url or os.getenv("LLM_BASE_URL")

        resolved_key = api_key
        if not resolved_key:
            for env_name in spec.env_keys:
                candidate = os.getenv(env_name)
                if candidate:
                    resolved_key = candidate
                    break
        if not resolved_key:
            resolved_key = os.getenv("LLM_API_KEY") or spec.fallback_api_key

        resolved_url = base_url
        if not resolved_url and spec.host_env_key:
            resolved_url = os.getenv(spec.host_env_key)
        if not resolved_url:
            resolved_url = os.getenv("LLM_BASE_URL") or spec.default_base_url
        return resolved_key, resolved_url

    def _default_model(self) -> str:
        spec = _SPEC_BY_NAME.get(self.provider)
        if spec is not None:
            return spec.default_model
        if self.provider == "custom":
            return self.model or "gpt-3.5-turbo"
        lowered_url = (os.getenv("LLM_BASE_URL") or "").lower()
        for candidate in _PROVIDER_SPECS:
            if any(marker in lowered_url for marker in candidate.host_markers):
                return candidate.default_model
        if "localhost" in lowered_url or "127.0.0.1" in lowered_url:
            return "local-model"
        return "gpt-3.5-turbo"

    def _create_client(self) -> OpenAI:
        return OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.timeout,
        )

    def _get_async_client(self) -> AsyncOpenAI:
        client = getattr(self, "_async_client", None)
        if client is None:
            client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout,
            )
            self._async_client = client
        return client

    def _build_request(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        stream: bool = False,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        base_kwargs = getattr(self, "kwargs", None)
        merged_kwargs = {
            **(base_kwargs if isinstance(base_kwargs, dict) else {}),
            **kwargs,
        }
        extra = {
            key: value
            for key, value in merged_kwargs.items()
            if key not in ("temperature", "max_tokens", "stream")
        }
        request: Dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "temperature": merged_kwargs.get("temperature", self.temperature),
            "max_tokens": merged_kwargs.get("max_tokens", self.max_tokens),
            **extra,
        }
        if stream:
            request["stream"] = True
        if tools is not None:
            request["tools"] = tools
            request["tool_choice"] = tool_choice or "auto"
        return request

    @staticmethod
    def extract_reasoning_content(message: object) -> str:
        if message is None:
            return ""
        raw = getattr(message, "reasoning_content", None)
        if raw is None and isinstance(message, dict):
            raw = message.get("reasoning_content")
        return raw.strip() if isinstance(raw, str) else ""

    # ---- Synchronous API ----

    def think(
        self,
        messages: Sequence[Dict[str, Any]],
        temperature: Optional[float] = None,
    ) -> Iterator[str]:
        try:
            response = self._client.chat.completions.create(
                **self._build_request(
                    messages,
                    stream=True,
                    temperature=temperature if temperature is not None else self.temperature,
                )
            )
            try:
                for chunk in response:
                    choices = list(getattr(chunk, "choices", None) or [])
                    if not choices:
                        continue
                    delta = getattr(choices[0], "delta", None)
                    content = (getattr(delta, "content", None) or "") if delta is not None else ""
                    if content:
                        yield content
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except Exception as exc:
            logger.warning("llm_stream_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc, streaming=True) from exc

    def stream_invoke(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Iterator[str]:
        yield from self.think(messages, temperature=kwargs.get("temperature"))

    def invoke_message(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Any:
        try:
            response = self._client.chat.completions.create(
                **self._build_request(messages, **kwargs)
            )
            return response.choices[0].message
        except Exception as exc:
            logger.warning("llm_invoke_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc) from exc

    def invoke(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> str:
        content = self.invoke_message(messages, **kwargs).content
        return str(content or "")

    def invoke_with_tools(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] = "auto",
        **kwargs: Any,
    ) -> Any:
        try:
            response = self._client.chat.completions.create(
                **self._build_request(messages, tools=tools, tool_choice=tool_choice, **kwargs)
            )
            return response.choices[0].message
        except Exception as exc:
            logger.warning("llm_tool_invoke_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc) from exc

    def _invoke_message_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        stream = None
        try:
            request = self._build_request(
                messages,
                stream=True,
                tools=tools,
                tool_choice=tool_choice,
                **kwargs,
            )
            stream = self._client.chat.completions.create(**request)
            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_parts: Dict[int, Dict[str, str]] = {}
            try:
                for chunk in stream:
                    if cancel_check and cancel_check():
                        break
                    emitted_content, emitted_reasoning = _accumulate_delta(
                        chunk, content_parts, reasoning_parts, tool_parts
                    )
                    if emitted_content and on_content:
                        on_content(emitted_content)
                    if emitted_reasoning and on_reasoning:
                        on_reasoning(emitted_reasoning)
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
            return _finalize_stream_message(content_parts, reasoning_parts, tool_parts)
        except Exception as exc:
            logger.warning("llm_native_stream_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc, streaming=True) from exc

    def invoke_message_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        return self._invoke_message_stream(
            messages,
            on_content=on_content,
            on_reasoning=on_reasoning,
            cancel_check=cancel_check,
            **kwargs,
        )

    def invoke_with_tools_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] = "auto",
        *,
        on_content: Optional[Callable[[str], None]] = None,
        on_reasoning: Optional[Callable[[str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        return self._invoke_message_stream(
            messages,
            tools=tools,
            tool_choice=tool_choice,
            on_content=on_content,
            on_reasoning=on_reasoning,
            cancel_check=cancel_check,
            **kwargs,
        )

    # ---- Native Async API (AsyncOpenAI) ----

    async def ainvoke_message(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Any:
        try:
            response = await self._get_async_client().chat.completions.create(
                **self._build_request(messages, **kwargs)
            )
            return response.choices[0].message
        except Exception as exc:
            logger.warning("llm_async_invoke_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc) from exc

    async def ainvoke(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> str:
        message = await self.ainvoke_message(messages, **kwargs)
        return str(getattr(message, "content", None) or "")

    async def ainvoke_with_tools(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] = "auto",
        **kwargs: Any,
    ) -> Any:
        try:
            response = await self._get_async_client().chat.completions.create(
                **self._build_request(messages, tools=tools, tool_choice=tool_choice, **kwargs)
            )
            return response.choices[0].message
        except Exception as exc:
            logger.warning("llm_async_tool_invoke_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc) from exc

    async def _ainvoke_message_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        on_content: Optional[Callable[[str], Any]] = None,
        on_reasoning: Optional[Callable[[str], Any]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str | dict[str, Any]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        stream = None
        try:
            request = self._build_request(
                messages,
                stream=True,
                tools=tools,
                tool_choice=tool_choice,
                **kwargs,
            )
            stream = await self._get_async_client().chat.completions.create(**request)
            content_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_parts: Dict[int, Dict[str, str]] = {}
            try:
                async for chunk in stream:
                    if cancel_check and cancel_check():
                        break
                    emitted_content, emitted_reasoning = _accumulate_delta(
                        chunk, content_parts, reasoning_parts, tool_parts
                    )
                    if emitted_content and on_content:
                        maybe_awaitable: Any = on_content(emitted_content)
                        if inspect.isawaitable(maybe_awaitable):
                            await maybe_awaitable
                    if emitted_reasoning and on_reasoning:
                        maybe_awaitable = on_reasoning(emitted_reasoning)
                        if inspect.isawaitable(maybe_awaitable):
                            await maybe_awaitable
            finally:
                aclose = getattr(stream, "close", None)
                if callable(aclose):
                    res = aclose()
                    if inspect.isawaitable(res):
                        await res
            return _finalize_stream_message(content_parts, reasoning_parts, tool_parts)
        except Exception as exc:
            logger.warning("llm_async_stream_failed exception_type=%s", type(exc).__name__)
            raise _safe_provider_failure(exc, streaming=True) from exc

    async def ainvoke_message_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        *,
        on_content: Optional[Callable[[str], Awaitable[None] | None]] = None,
        on_reasoning: Optional[Callable[[str], Awaitable[None] | None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        return await self._ainvoke_message_stream(
            messages,
            on_content=on_content,
            on_reasoning=on_reasoning,
            cancel_check=cancel_check,
            **kwargs,
        )

    async def ainvoke_with_tools_stream(
        self,
        messages: Sequence[Dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: str | dict[str, Any] = "auto",
        *,
        on_content: Optional[Callable[[str], Awaitable[None] | None]] = None,
        on_reasoning: Optional[Callable[[str], Awaitable[None] | None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        return await self._ainvoke_message_stream(
            messages,
            tools=tools,
            tool_choice=tool_choice,
            on_content=on_content,
            on_reasoning=on_reasoning,
            cancel_check=cancel_check,
            **kwargs,
        )

    def close(self) -> None:
        sync_client = getattr(self, "_client", None)
        if sync_client is not None:
            close_fn = getattr(sync_client, "close", None)
            if callable(close_fn):
                close_fn()

    async def aclose(self) -> None:
        async_client = getattr(self, "_async_client", None)
        if async_client is not None:
            await async_client.close()
            self._async_client = None
        self.close()


# Compatibility alias retained for existing callers.
HelloAgentsLLM = NoaLLMClient
