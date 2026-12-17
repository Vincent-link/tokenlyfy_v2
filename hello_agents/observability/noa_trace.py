"""Opt-in, privacy-preserving execution traces for Noa evaluations.

The production path only performs one ``ContextVar.get`` per tool call.  A trace
is collected exclusively inside :func:`capture_noa_trace`; tool results are
hashed rather than retained and potentially sensitive arguments are redacted.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any

_REDACTED = "[REDACTED]"
_MAX_DEPTH = 8
_MAX_ITEMS = 100
_MAX_STRING_LENGTH = 1_000

_SENSITIVE_KEY = re.compile(
    r"(?:^|[_\-.])(?:"
    r"api[_\-.]?key|access[_\-.]?key|private[_\-.]?key|secret[_\-.]?key|"
    r"token|access[_\-.]?token|refresh[_\-.]?token|id[_\-.]?token|"
    r"secret|client[_\-.]?secret|password|passwd|pwd|cookie|authorization|"
    r"mnemonic|seed(?:[_\-.]?phrase)?|recovery[_\-.]?phrase"
    r")(?:$|[_\-.])",
    re.IGNORECASE,
)
_INLINE_SECRET = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?key|private[_-]?key|secret|token|"
    r"access[_-]?token|refresh[_-]?token|password|passwd|pwd|cookie|"
    r"authorization|mnemonic|seed(?:[_-]?phrase)?)\b"
    r"(\s*[=:]\s*)([^,;&\n]+)"
)
_BEARER_SECRET = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_PEM_PRIVATE_KEY = re.compile(
    r"-----BEGIN(?: [A-Z0-9]+)? PRIVATE KEY-----.*?"
    r"-----END(?: [A-Z0-9]+)? PRIVATE KEY-----",
    re.DOTALL,
)
_RAW_PRIVATE_KEY = re.compile(
    r"^(?:0x)?[0-9a-fA-F]{64}$|^[1-9A-HJ-NP-Za-km-z]{80,100}$"
)

# ``token`` normally means an authentication credential and is therefore
# redacted.  A small, explicit tool+field allowlist handles public asset symbols
# without weakening the default policy.  Values still pass through the generic
# private-key/credential-shape sanitizer below.
_PUBLIC_TOOL_ARGUMENTS: dict[str, frozenset[str]] = {
    "inspect_solana_token_risk": frozenset({"token"}),
}


def _sanitize_text(value: str) -> str:
    """Redact common inline credential forms and bound retained text size."""
    if _RAW_PRIVATE_KEY.fullmatch(value.strip()):
        return _REDACTED
    value = _PEM_PRIVATE_KEY.sub(_REDACTED, value)
    value = _BEARER_SECRET.sub(f"Bearer {_REDACTED}", value)
    value = _INLINE_SECRET.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{_REDACTED}", value
    )
    if len(value) > _MAX_STRING_LENGTH:
        return value[:_MAX_STRING_LENGTH] + "...[TRUNCATED]"
    return value


def redact_trace_value(value: Any, *, _depth: int = 0) -> Any:
    """Return a bounded JSON-compatible value with credentials removed.

    Unknown object representations are deliberately not retained because their
    ``repr`` may expose a credential.  This function is intentionally more
    conservative than application logging: evaluation usefulness never takes
    precedence over secret safety.
    """
    if _depth >= _MAX_DEPTH:
        return "[MAX_DEPTH]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_text(value)
    if isinstance(value, bytes):
        return f"[BYTES:{len(value)}]"
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for index, (raw_key, item) in enumerate(value.items()):
            if index >= _MAX_ITEMS:
                sanitized["[TRUNCATED]"] = f"{len(value) - _MAX_ITEMS} more items"
                break
            key = str(raw_key)[:200]
            sanitized[key] = (
                _REDACTED
                if _SENSITIVE_KEY.search(key)
                else redact_trace_value(item, _depth=_depth + 1)
            )
        return sanitized
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if len(items) == 64 and all(
            isinstance(item, int) and 0 <= item <= 255 for item in items
        ):
            return "[REDACTED_POSSIBLE_SECRET_KEY]"
        sanitized_items = [
            redact_trace_value(item, _depth=_depth + 1) for item in items[:_MAX_ITEMS]
        ]
        if len(items) > _MAX_ITEMS:
            sanitized_items.append(f"[TRUNCATED:{len(items) - _MAX_ITEMS}]")
        return sanitized_items
    return f"[OBJECT:{type(value).__name__}]"


def _redact_tool_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    safe_arguments = redact_trace_value(arguments)
    if not isinstance(safe_arguments, dict):
        safe_arguments = {"input": safe_arguments}

    # Restore only explicitly public semantic fields.  Calling
    # ``redact_trace_value`` on the value itself retains "ZEC" while still
    # redacting raw private-key shapes and nested sensitive fields.
    for field in _PUBLIC_TOOL_ARGUMENTS.get(name, frozenset()):
        if field in arguments:
            safe_arguments[field] = redact_trace_value(arguments[field])
    return safe_arguments


def _stable_result_hash(result: Any) -> str:
    """Hash a tool result without retaining the result itself."""
    if isinstance(result, bytes):
        raw = result
    elif isinstance(result, str):
        raw = result.encode("utf-8", errors="replace")
    else:
        try:
            raw = json.dumps(
                result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        except (TypeError, ValueError):
            # Never fall back to repr: arbitrary repr implementations may leak.
            raw = f"[OBJECT:{type(result).__name__}]".encode()
    return hashlib.sha256(raw).hexdigest()


def _status_for_result(result: Any) -> str:
    if not isinstance(result, str):
        return "success"
    normalized = result.lstrip()
    lowered = normalized.lower()
    if "超时" in normalized or "timed out" in lowered or lowered.startswith("timeout"):
        return "timeout"
    if "取消" in normalized or "cancelled" in lowered or "canceled" in lowered:
        return "cancelled"
    if normalized.startswith("错误") or lowered.startswith(
        ("error", "failed", "failure")
    ):
        return "error"
    if normalized.startswith("{"):
        try:
            payload = json.loads(normalized)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict) and (
            payload.get("ok") is False or bool(payload.get("error"))
        ):
            return "error"
    return "success"


@dataclass(frozen=True)
class NoaToolTraceEvent:
    """One completed tool invocation suitable for JSONL evaluation artifacts."""

    call_id: str
    order: int
    name: str
    arguments: dict[str, Any]
    status: str
    result_sha256: str | None
    error: str | None
    latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _PendingToolCall:
    call_id: str
    order: int
    name: str
    arguments: dict[str, Any]
    started_at: float


class NoaTraceCollector:
    """Thread-safe in-memory collector scoped by :func:`capture_noa_trace`."""

    def __init__(self) -> None:
        self._events: list[NoaToolTraceEvent] = []
        self._next_order = 1
        self._lock = threading.Lock()

    def start_tool_call(
        self, call_id: str, name: str, arguments: dict[str, Any]
    ) -> _PendingToolCall:
        with self._lock:
            order = self._next_order
            self._next_order += 1
        safe_arguments = _redact_tool_arguments(name, arguments)
        return _PendingToolCall(
            call_id=str(call_id or ""),
            order=order,
            name=str(name),
            arguments=safe_arguments,
            started_at=time.perf_counter(),
        )

    def finish_tool_call(
        self,
        pending: _PendingToolCall,
        *,
        result: Any = None,
        exception: BaseException | None = None,
    ) -> None:
        error: str | None
        if exception is not None:
            status = "error"
            # Exception messages are uncontrolled third-party strings and may
            # echo credentials.  The class is sufficient for aggregate evals.
            error = type(exception).__name__
            result_hash = None
        else:
            status = _status_for_result(result)
            error = {
                "timeout": "tool_timeout",
                "cancelled": "tool_cancelled",
                "error": "tool_returned_error",
            }.get(status)
            result_hash = _stable_result_hash(result)
        event = NoaToolTraceEvent(
            call_id=pending.call_id,
            order=pending.order,
            name=pending.name,
            arguments=pending.arguments,
            status=status,
            result_sha256=result_hash,
            error=error,
            latency_ms=round(
                max(0.0, (time.perf_counter() - pending.started_at) * 1_000), 3
            ),
        )
        with self._lock:
            self._events.append(event)

    @property
    def events(self) -> list[NoaToolTraceEvent]:
        with self._lock:
            return sorted(self._events, key=lambda event: event.order)

    def to_dict(self) -> list[dict[str, Any]]:
        return [event.to_dict() for event in self.events]


_ACTIVE_TRACE: ContextVar[NoaTraceCollector | None] = ContextVar(
    "noa_active_evaluation_trace", default=None
)


def get_active_noa_trace() -> NoaTraceCollector | None:
    """Return the active collector, or ``None`` on the default production path."""
    return _ACTIVE_TRACE.get()


@contextmanager
def capture_noa_trace(
    collector: NoaTraceCollector | None = None,
) -> Iterator[NoaTraceCollector]:
    """Capture Noa tool calls within the current context.

    Context variables keep concurrent requests isolated and restore an outer
    collector correctly when capture contexts are nested.
    """
    active = collector or NoaTraceCollector()
    token = _ACTIVE_TRACE.set(active)
    try:
        yield active
    finally:
        _ACTIVE_TRACE.reset(token)


__all__ = [
    "NoaToolTraceEvent",
    "NoaTraceCollector",
    "capture_noa_trace",
    "get_active_noa_trace",
    "redact_trace_value",
]
