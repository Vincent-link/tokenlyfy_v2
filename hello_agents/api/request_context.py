"""Request-local context shared by independently registered routers."""

from contextvars import ContextVar
from typing import Any

_current_request: ContextVar[Any] = ContextVar("current_request", default=None)
