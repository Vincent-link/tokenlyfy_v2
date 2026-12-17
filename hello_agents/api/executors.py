"""Isolated threadpool bulkheads separating critical DB/auth work from external I/O."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextvars
from functools import partial
import os
import threading
from typing import Any, Callable, TypeVar

_T = TypeVar("_T")

_LOCK = threading.Lock()
_CRITICAL_DB_EXECUTOR: ThreadPoolExecutor | None = None
_EXTERNAL_IO_EXECUTOR: ThreadPoolExecutor | None = None


def _bounded_int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def get_critical_db_executor() -> ThreadPoolExecutor:
    """Return the dedicated bounded threadpool for auth and core DB operations."""
    global _CRITICAL_DB_EXECUTOR
    with _LOCK:
        if _CRITICAL_DB_EXECUTOR is None:
            workers = _bounded_int_env("API_CRITICAL_DB_WORKERS", 16, 4, 64)
            _CRITICAL_DB_EXECUTOR = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="noa-crit-db",
            )
        return _CRITICAL_DB_EXECUTOR


def get_external_io_executor() -> ThreadPoolExecutor:
    """Return the isolated bounded threadpool for slow/blocking external HTTP or RPC calls."""
    global _EXTERNAL_IO_EXECUTOR
    with _LOCK:
        if _EXTERNAL_IO_EXECUTOR is None:
            workers = _bounded_int_env("API_EXTERNAL_IO_WORKERS", 24, 4, 128)
            _EXTERNAL_IO_EXECUTOR = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="noa-ext-io",
            )
        return _EXTERNAL_IO_EXECUTOR


async def run_in_critical_db(
    func: Callable[..., _T],
    *args: Any,
    **kwargs: Any,
) -> _T:
    """Execute a synchronous DB/auth call on the critical-DB bulkhead preserving contextvars."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = partial(ctx.run, partial(func, *args, **kwargs))
    return await loop.run_in_executor(get_critical_db_executor(), call)


async def run_in_external_io(
    func: Callable[..., _T],
    *args: Any,
    **kwargs: Any,
) -> _T:
    """Execute a blocking external I/O or agent-loop call isolated from auth/DB workers."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    call = partial(ctx.run, partial(func, *args, **kwargs))
    return await loop.run_in_executor(get_external_io_executor(), call)


def shutdown_executors(*, wait_critical_db: bool = True) -> None:
    """Shut down and reset both dedicated threadpools."""
    global _CRITICAL_DB_EXECUTOR, _EXTERNAL_IO_EXECUTOR
    with _LOCK:
        critical_db = _CRITICAL_DB_EXECUTOR
        external_io = _EXTERNAL_IO_EXECUTOR
        _CRITICAL_DB_EXECUTOR = None
        _EXTERNAL_IO_EXECUTOR = None
    if external_io is not None:
        external_io.shutdown(wait=False, cancel_futures=True)
    if critical_db is not None:
        critical_db.shutdown(wait=wait_critical_db, cancel_futures=True)
