"""Clean-room OpenAI-compatible LLM transport client for Noa (sync & native async)."""

from __future__ import annotations

from dataclasses import dataclass
import inspect
import logging
import os
import re
import time
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Dict, Iterator, Literal, Optional, Sequence

from openai import AsyncOpenAI, OpenAI

from ..observability.metrics import METRICS
from .deepseek_env import normalize_deepseek_model
from .exceptions import HelloAgentsException
from .providers import (
    PROVIDER_SPECS as _PROVIDER_SPECS,
    ProviderSpec as _ProviderSpec,
    SPEC_BY_NAME as _SPEC_BY_NAME,
    _REAL_ASYNC_OPENAI as _DEFAULT_ASYNC_OPENAI,
    aclose_provider_pools,
    default_model_for_provider,
    detect_provider,
    get_pooled_async_openai,
    is_gemini_target,
    resolve_provider_credentials,
)

logger = logging.getLogger(__name__)

SUPPORTED_PROVIDERS = Literal[
    "openai",
    "deepseek",
    "qwen",
    "gemini",
    "google",
    "modelscope",
    "kimi",
    "zhipu",
    "ollama",
    "vllm",
    "local",
    "auto",
    "custom",
]


_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,48}$")


def _resolve_max_retries(explicit: Optional[int]) -> int:
    if explicit is not None:
        return max(0, min(3, int(explicit)))
    try:
        value = int(os.getenv("LLM_MAX_RETRIES", "1"))
    except (TypeError, ValueError):
        value = 1
    return max(0, min(3, value))


def _safe_error_log_fields(exc: Exception) -> tuple[str, str]:
    status_raw = getattr(exc, "status_code", None)
    status_str = (
        str(status_raw)
        if isinstance(status_raw, int) and not isinstance(status_raw, bool)
        else "none"
    )
    code_raw = getattr(exc, "code", None)
    code_str = (
        code_raw
        if isinstance(code_raw, str) and _SAFE_ERROR_CODE_RE.fullmatch(code_raw)
        else "none"
    )
    return status_str, code_str


def _extract_non_neg_int(obj: Any, key: str) -> int:
    val = obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)
    return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else 0


def _extract_usage_dict(usage: Any) -> Optional[Dict[str, int]]:
    if usage is None:
        return None
    prompt_tokens = _extract_non_neg_int(usage, "prompt_tokens")
    completion_tokens = _extract_non_neg_int(usage, "completion_tokens")
    details = (
        usage.get("completion_tokens_details")
        if isinstance(usage, dict)
        else getattr(usage, "completion_tokens_details", None)
    )
    reasoning_tokens = _extract_non_neg_int(details, "reasoning_tokens") if details is not None else 0
    if reasoning_tokens == 0:
        reasoning_tokens = _extract_non_neg_int(usage, "thoughts_token_count")
    if (
        prompt_tokens == 0
        and completion_tokens == 0
        and reasoning_tokens == 0
        and not isinstance(usage, dict)
        and not isinstance(getattr(usage, "prompt_tokens", None), int)
        and not isinstance(getattr(usage, "completion_tokens", None), int)
    ):
        return None
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
    }


def _safe_provider_failure(exc: Exception, *, streaming: bool = False) -> HelloAgentsException:
    """Map upstream transport errors to sanitized categories without leaking URLs or bodies."""
    status_code = getattr(exc, "status_code", None)
    raw = str(exc).lower()
    if status_code in {401, 403} or any(
        marker in raw
        for marker in (
            "401",
            "403",
            "api key",
            "apikey",
            "unauthorized",
            "authentication",
            "permission_denied",
            "permission denied",
            "reported as leaked",
        )
    ):
        category = "authentication failed"
    elif status_code in {402, 429} or any(
        marker in raw
        for marker in (
            "429",
            "402",
            "rate limit",
            "quota",
            "insufficient balance",
            "payment_required",
            "payment required",
            "resource_exhausted",
            "billing",
            "failed_precondition",
        )
    ):
        category = "quota or rate limit"
    elif any(marker in raw for marker in ("timeout", "timed out")):
        category = "request timeout"
    elif status_code == 404 or any(
        marker in raw for marker in ("404", "model_not_found", "not_found")
    ):
        category = "model or endpoint not found"
    elif status_code == 400 or any(
        marker in raw
        for marker in (
            "invalid_request",
            "bad request",
            "parameter_unknown",
            "missing_thought_signature",
        )
    ):
        category = "invalid request"
    else:
        category = "provider unavailable"
    operation = "LLM流式调用失败" if streaming else "LLM调用失败"
    return HelloAgentsException(f"{operation}: {category}")


def _extract_tool_call_extra_content(call: Any) -> Optional[Dict[str, Any]]:
    extra_content = getattr(call, "extra_content", None)
    if extra_content is None:
        model_extra = getattr(call, "model_extra", None)
        if isinstance(model_extra, dict):
            extra_content = model_extra.get("extra_content")
    return dict(extra_content) if isinstance(extra_content, dict) and extra_content else None


def _accumulate_delta(
    chunk: Any,
    content_parts: list[str],
    reasoning_parts: list[str],
    tool_parts: Dict[int, Dict[str, Any]],
    tool_state: Optional[Dict[str, Any]] = None,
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

    by_id = (
        tool_state.setdefault("by_id", {})
        if isinstance(tool_state, dict)
        else {
            slot["id"]: slot_idx
            for slot_idx, slot in tool_parts.items()
            if isinstance(slot.get("id"), str) and slot["id"]
        }
    )
    by_pos = tool_state.setdefault("by_pos", {}) if isinstance(tool_state, dict) else {}

    for fallback_index, call_delta in enumerate(
        list(getattr(delta, "tool_calls", None) or [])
    ):
        call_id = getattr(call_delta, "id", None)
        index = getattr(call_delta, "index", None)
        if isinstance(index, int):
            by_pos[fallback_index] = index
            if isinstance(call_id, str) and call_id:
                by_id[call_id] = index
        else:
            if isinstance(call_id, str) and call_id:
                if call_id in by_id:
                    index = by_id[call_id]
                else:
                    existing = tool_parts.get(fallback_index)
                    if existing is not None and (
                        existing.get("id") or existing.get("name") or existing.get("arguments")
                    ):
                        index = max(tool_parts.keys(), default=-1) + 1
                    else:
                        index = fallback_index
                    by_id[call_id] = index
            elif fallback_index in by_pos:
                index = by_pos[fallback_index]
            elif tool_parts and fallback_index == 0:
                index = max(tool_parts.keys())
            else:
                index = fallback_index
            by_pos[fallback_index] = index
        slot = tool_parts.setdefault(
            index,
            {"id": "", "type": "function", "name": "", "arguments": "", "extra_content": None},
        )
        if isinstance(call_id, str) and call_id:
            slot["id"] = call_id
        call_type = getattr(call_delta, "type", None)
        if isinstance(call_type, str) and call_type:
            slot["type"] = call_type
        extra_content = _extract_tool_call_extra_content(call_delta)
        if extra_content is not None:
            slot["extra_content"] = extra_content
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
    tool_parts: Dict[int, Dict[str, Any]],
    *,
    finish_reason: Optional[str] = None,
    usage: Optional[Dict[str, int]] = None,
) -> SimpleNamespace:
    tool_calls = []
    for index, slot in sorted(tool_parts.items()):
        call_fields: Dict[str, Any] = {
            "id": slot["id"] or f"call_{index}",
            "type": slot["type"] or "function",
            "function": SimpleNamespace(
                name=slot["name"],
                arguments=slot["arguments"],
            ),
        }
        if isinstance(slot.get("extra_content"), dict) and slot["extra_content"]:
            call_fields["extra_content"] = slot["extra_content"]
        tool_calls.append(SimpleNamespace(**call_fields))
    return SimpleNamespace(
        content="".join(content_parts),
        reasoning_content="".join(reasoning_parts),
        tool_calls=tool_calls,
        finish_reason=finish_reason,
        usage=usage,
    )


class NoaLLMClient:
    """OpenAI-compatible LLM client supporting both synchronous and async execution."""

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        provider: Optional[SUPPORTED_PROVIDERS] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[int] = None,
        max_retries: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        self.model = model or os.getenv("LLM_MODEL_ID") or ""
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout or int(os.getenv("LLM_TIMEOUT", "60"))
        self.max_retries = _resolve_max_retries(max_retries)
        self.last_finish_reason: Optional[str] = None
        self.last_usage: Optional[Dict[str, int]] = None
        self.kwargs = kwargs

        requested = (provider or "").strip().lower() if provider else None
        if requested == "google":
            requested = "gemini"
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

        self._sync_client: OpenAI | None = None
        self._async_client: AsyncOpenAI | None = None
        self._async_client_is_pooled: bool = False

    @property
    def _client(self) -> OpenAI:
        client = getattr(self, "_sync_client", None)
        if client is None:
            client = self._create_client()
            self._sync_client = client
        return client

    @_client.setter
    def _client(self, value: OpenAI) -> None:
        self._sync_client = value

    def _detect_provider(self, api_key: Optional[str], base_url: Optional[str]) -> str:
        return detect_provider(api_key, base_url)

    def _resolve_credentials(
        self, api_key: Optional[str], base_url: Optional[str]
    ) -> tuple[Optional[str], Optional[str]]:
        return resolve_provider_credentials(self.provider, api_key, base_url)

    def _default_model(self) -> str:
        return default_model_for_provider(self.provider, self.model, self.base_url)

    def _create_client(self) -> OpenAI:
        return OpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=self.timeout,
            max_retries=getattr(self, "max_retries", 1),
        )

    def _get_async_client(self) -> AsyncOpenAI:
        client = getattr(self, "_async_client", None)
        if client is None:
            retries = int(getattr(self, "max_retries", 1))
            if AsyncOpenAI is _DEFAULT_ASYNC_OPENAI:
                client = get_pooled_async_openai(
                    api_key=self.api_key or "",
                    base_url=self.base_url or "",
                    timeout=float(self.timeout),
                    max_retries=retries,
                )
                self._async_client_is_pooled = True
            else:
                client = AsyncOpenAI(
                    api_key=self.api_key,
                    base_url=self.base_url,
                    timeout=self.timeout,
                    max_retries=retries,
                )
                self._async_client_is_pooled = False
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
            **extra,
        }
        temperature = merged_kwargs.get("temperature", getattr(self, "temperature", None))
        if temperature is not None and not is_gemini_target(
            getattr(self, "provider", None),
            getattr(self, "base_url", None),
            getattr(self, "model", None),
        ):
            request["temperature"] = temperature
        max_tokens = merged_kwargs.get("max_tokens", getattr(self, "max_tokens", None))
        if max_tokens is not None:
            request["max_tokens"] = max_tokens
        if stream:
            request["stream"] = True
            if "stream_options" not in extra:
                request["stream_options"] = {"include_usage": True}
        if tools:
            request["tools"] = tools
            request["tool_choice"] = tool_choice or "auto"
        return request

    def _record_llm_metrics(
        self,
        *,
        started_at: float,
        status: str,
        finish_reason: Optional[str] = None,
        usage: Any = None,
    ) -> None:
        self.last_finish_reason = finish_reason
        usage_dict = _extract_usage_dict(usage)
        self.last_usage = usage_dict
        duration = max(0.0, time.monotonic() - started_at)
        METRICS.observe_llm_call(
            provider=str(getattr(self, "provider", None) or "unknown"),
            model=str(getattr(self, "model", None) or "unknown"),
            status=status,
            finish_reason=finish_reason or "unknown",
            duration_seconds=duration,
            prompt_tokens=usage_dict.get("prompt_tokens", 0) if usage_dict else 0,
            completion_tokens=usage_dict.get("completion_tokens", 0) if usage_dict else 0,
            reasoning_tokens=usage_dict.get("reasoning_tokens", 0) if usage_dict else 0,
        )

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
        **kwargs: Any,
    ) -> Iterator[str]:
        started_at = time.monotonic()
        last_finish_reason: Optional[str] = None
        last_usage: Any = None
        try:
            build_kwargs = dict(kwargs)
            if temperature is not None:
                build_kwargs["temperature"] = temperature
            response = self._client.chat.completions.create(
                **self._build_request(
                    messages,
                    stream=True,
                    **build_kwargs,
                )
            )
            try:
                for chunk in response:
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        last_usage = chunk_usage
                    choices = list(getattr(chunk, "choices", None) or [])
                    if not choices:
                        continue
                    raw_fr = getattr(choices[0], "finish_reason", None)
                    if isinstance(raw_fr, str) and raw_fr:
                        last_finish_reason = raw_fr
                    delta = getattr(choices[0], "delta", None)
                    content = (getattr(delta, "content", None) or "") if delta is not None else ""
                    if content:
                        yield content
                self._record_llm_metrics(
                    started_at=started_at,
                    status="ok",
                    finish_reason=last_finish_reason,
                    usage=last_usage,
                )
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_stream_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
            raise _safe_provider_failure(exc, streaming=True) from exc

    def stream_invoke(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Iterator[str]:
        yield from self.think(messages, **kwargs)

    def invoke_message(self, messages: Sequence[Dict[str, Any]], **kwargs: Any) -> Any:
        started_at = time.monotonic()
        try:
            response = self._client.chat.completions.create(
                **self._build_request(messages, **kwargs)
            )
            choices = list(getattr(response, "choices", None) or [])
            raw_fr = getattr(choices[0], "finish_reason", None) if choices else None
            finish_reason = raw_fr if isinstance(raw_fr, str) and raw_fr else None
            self._record_llm_metrics(
                started_at=started_at,
                status="ok",
                finish_reason=finish_reason,
                usage=getattr(response, "usage", None),
            )
            return choices[0].message
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_invoke_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        started_at = time.monotonic()
        try:
            response = self._client.chat.completions.create(
                **self._build_request(messages, tools=tools, tool_choice=tool_choice, **kwargs)
            )
            choices = list(getattr(response, "choices", None) or [])
            raw_fr = getattr(choices[0], "finish_reason", None) if choices else None
            finish_reason = raw_fr if isinstance(raw_fr, str) and raw_fr else None
            self._record_llm_metrics(
                started_at=started_at,
                status="ok",
                finish_reason=finish_reason,
                usage=getattr(response, "usage", None),
            )
            return choices[0].message
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_tool_invoke_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        started_at = time.monotonic()
        stream = None
        last_finish_reason: Optional[str] = None
        last_usage: Any = None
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
            tool_parts: Dict[int, Dict[str, Any]] = {}
            tool_state: Dict[str, Any] = {"by_id": {}, "by_pos": {}}
            try:
                for chunk in stream:
                    if cancel_check and cancel_check():
                        break
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        last_usage = chunk_usage
                    choices = list(getattr(chunk, "choices", None) or [])
                    if choices:
                        raw_fr = getattr(choices[0], "finish_reason", None)
                        if isinstance(raw_fr, str) and raw_fr:
                            last_finish_reason = raw_fr
                    emitted_content, emitted_reasoning = _accumulate_delta(
                        chunk,
                        content_parts,
                        reasoning_parts,
                        tool_parts,
                        tool_state=tool_state,
                    )
                    if emitted_content and on_content:
                        on_content(emitted_content)
                    if emitted_reasoning and on_reasoning:
                        on_reasoning(emitted_reasoning)
            finally:
                close = getattr(stream, "close", None)
                if callable(close):
                    close()
            status = "cancelled" if (cancel_check and cancel_check()) else "ok"
            self._record_llm_metrics(
                started_at=started_at,
                status=status,
                finish_reason=last_finish_reason,
                usage=last_usage,
            )
            return _finalize_stream_message(
                content_parts,
                reasoning_parts,
                tool_parts,
                finish_reason=last_finish_reason,
                usage=_extract_usage_dict(last_usage),
            )
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_native_stream_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        started_at = time.monotonic()
        try:
            response = await self._get_async_client().chat.completions.create(
                **self._build_request(messages, **kwargs)
            )
            choices = list(getattr(response, "choices", None) or [])
            raw_fr = getattr(choices[0], "finish_reason", None) if choices else None
            finish_reason = raw_fr if isinstance(raw_fr, str) and raw_fr else None
            self._record_llm_metrics(
                started_at=started_at,
                status="ok",
                finish_reason=finish_reason,
                usage=getattr(response, "usage", None),
            )
            return choices[0].message
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_async_invoke_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        started_at = time.monotonic()
        try:
            response = await self._get_async_client().chat.completions.create(
                **self._build_request(messages, tools=tools, tool_choice=tool_choice, **kwargs)
            )
            choices = list(getattr(response, "choices", None) or [])
            raw_fr = getattr(choices[0], "finish_reason", None) if choices else None
            finish_reason = raw_fr if isinstance(raw_fr, str) and raw_fr else None
            self._record_llm_metrics(
                started_at=started_at,
                status="ok",
                finish_reason=finish_reason,
                usage=getattr(response, "usage", None),
            )
            return choices[0].message
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_async_tool_invoke_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        started_at = time.monotonic()
        stream = None
        last_finish_reason: Optional[str] = None
        last_usage: Any = None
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
            tool_parts: Dict[int, Dict[str, Any]] = {}
            tool_state: Dict[str, Any] = {"by_id": {}, "by_pos": {}}
            try:
                async for chunk in stream:
                    if cancel_check and cancel_check():
                        break
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        last_usage = chunk_usage
                    choices = list(getattr(chunk, "choices", None) or [])
                    if choices:
                        raw_fr = getattr(choices[0], "finish_reason", None)
                        if isinstance(raw_fr, str) and raw_fr:
                            last_finish_reason = raw_fr
                    emitted_content, emitted_reasoning = _accumulate_delta(
                        chunk,
                        content_parts,
                        reasoning_parts,
                        tool_parts,
                        tool_state=tool_state,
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
            status = "cancelled" if (cancel_check and cancel_check()) else "ok"
            self._record_llm_metrics(
                started_at=started_at,
                status=status,
                finish_reason=last_finish_reason,
                usage=last_usage,
            )
            return _finalize_stream_message(
                content_parts,
                reasoning_parts,
                tool_parts,
                finish_reason=last_finish_reason,
                usage=_extract_usage_dict(last_usage),
            )
        except Exception as exc:
            self._record_llm_metrics(started_at=started_at, status="error")
            status_str, code_str = _safe_error_log_fields(exc)
            logger.warning(
                "llm_async_stream_failed exception_type=%s status_code=%s error_code=%s",
                type(exc).__name__,
                status_str,
                code_str,
            )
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
        sync_client = getattr(self, "_sync_client", None)
        if sync_client is not None:
            close_fn = getattr(sync_client, "close", None)
            if callable(close_fn):
                close_fn()

    async def aclose(self) -> None:
        async_client = getattr(self, "_async_client", None)
        if async_client is not None:
            if not getattr(self, "_async_client_is_pooled", False):
                await async_client.close()
            self._async_client = None
            self._async_client_is_pooled = False
        self.close()


# Compatibility alias retained for existing callers.
HelloAgentsLLM = NoaLLMClient
