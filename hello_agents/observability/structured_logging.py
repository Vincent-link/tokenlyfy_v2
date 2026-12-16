"""Structured JSON logging and request-scoped trace_id propagation for Noa."""

from __future__ import annotations

from contextvars import ContextVar, Token
from datetime import datetime, timezone
import json
import logging
import os
import re
import uuid
from typing import Any

_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
trace_id_var: ContextVar[str] = ContextVar("noa_trace_id", default="")


def sanitize_trace_id(raw: str | None) -> str:
    candidate = str(raw or "").strip()
    if candidate and _TRACE_ID_RE.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


def get_trace_id() -> str:
    return trace_id_var.get()


def bind_trace_id(raw: str | None = None) -> tuple[str, Token[str]]:
    trace_id = sanitize_trace_id(raw)
    return trace_id, trace_id_var.set(trace_id)


def reset_trace_id(token: Token[str]) -> None:
    trace_id_var.reset(token)


class TraceIdFilter(logging.Filter):
    """Attach the active request trace_id to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        setattr(record, "trace_id", trace_id_var.get() or "-")
        return True


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON log records without leaking raw secrets."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", None) or trace_id_var.get() or "-",
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


def configure_structured_logging(*, force_json: bool = False) -> None:
    """Configure root logging with trace_id filter and optional JSON formatting."""
    log_format = (os.getenv("LOG_FORMAT") or "").strip().lower()
    env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    use_json = force_json or log_format == "json" or (not log_format and env in {"production", "prod"})

    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
    for handler in root.handlers:
        if not any(isinstance(f, TraceIdFilter) for f in handler.filters):
            handler.addFilter(TraceIdFilter())
        if use_json:
            handler.setFormatter(JsonLogFormatter())
