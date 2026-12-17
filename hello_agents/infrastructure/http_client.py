"""Shared pooled httpx clients for Noa backend HTTP and RPC transport."""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Any

import httpx

_LOCK = threading.Lock()
_SYNC_CLIENT: httpx.Client | None = None
_ASYNC_CLIENT: httpx.AsyncClient | None = None
_ASYNC_LOOP: asyncio.AbstractEventLoop | None = None


def _bounded_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _bounded_float_env(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def get_http_limits() -> httpx.Limits:
    """Return bounded HTTP connection pool limits configurable via environment."""
    max_connections = _bounded_int_env("HTTP_MAX_CONNECTIONS", 100, 10, 1000)
    max_keepalive = _bounded_int_env(
        "HTTP_MAX_KEEPALIVE_CONNECTIONS",
        min(40, max_connections),
        5,
        max_connections,
    )
    keepalive_expiry = _bounded_float_env(
        "HTTP_KEEPALIVE_EXPIRY_SECONDS", 30.0, 5.0, 300.0
    )
    return httpx.Limits(
        max_keepalive_connections=max_keepalive,
        max_connections=max_connections,
        keepalive_expiry=keepalive_expiry,
    )


_DEFAULT_LIMITS: httpx.Limits | None = None


def get_sync_http_client() -> httpx.Client:
    """Return a process-wide pooled httpx.Client for synchronous worker/thread calls."""
    global _SYNC_CLIENT
    with _LOCK:
        if _SYNC_CLIENT is None or _SYNC_CLIENT.is_closed:
            _SYNC_CLIENT = httpx.Client(
                limits=get_http_limits(),
                follow_redirects=False,
                timeout=15.0,
            )
        return _SYNC_CLIENT


def get_async_http_client() -> httpx.AsyncClient:
    """Return a pooled httpx.AsyncClient bound to the current running event loop."""
    global _ASYNC_CLIENT, _ASYNC_LOOP
    try:
        current_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None
    with _LOCK:
        if (
            _ASYNC_CLIENT is None
            or _ASYNC_CLIENT.is_closed
            or (current_loop is not None and _ASYNC_LOOP is not current_loop)
        ):
            _ASYNC_CLIENT = httpx.AsyncClient(
                limits=get_http_limits(),
                follow_redirects=False,
                timeout=15.0,
            )
            _ASYNC_LOOP = current_loop
        return _ASYNC_CLIENT


def http_get(url: str, **kwargs: Any) -> httpx.Response:
    return get_sync_http_client().get(url, **kwargs)


def http_post(url: str, **kwargs: Any) -> httpx.Response:
    return get_sync_http_client().post(url, **kwargs)


def close_sync_http_client() -> None:
    global _SYNC_CLIENT
    with _LOCK:
        client = _SYNC_CLIENT
        _SYNC_CLIENT = None
    if client is not None and not client.is_closed:
        client.close()


async def aclose_http_clients() -> None:
    global _ASYNC_CLIENT, _ASYNC_LOOP
    with _LOCK:
        async_client = _ASYNC_CLIENT
        _ASYNC_CLIENT = None
        _ASYNC_LOOP = None
    if async_client is not None and not async_client.is_closed:
        await async_client.aclose()
    close_sync_http_client()
