"""Rate limiters for local development and multi-worker production deployments."""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import os
from threading import Lock
from time import monotonic, time_ns
from typing import Any, Deque, Dict, Protocol
import uuid

from hello_agents.observability.metrics import METRICS


def _rate_limit_metric_bucket(key: str) -> str:
    raw = str(key or "").strip()
    if not raw:
        return "unknown"
    parts = raw.split(":")
    if parts[0] == "expensive" and len(parts) >= 3:
        return f"{parts[0]}:{parts[1]}:{parts[2]}"[:64]
    if len(parts) >= 3 and parts[1] in {"user", "ip", "wallet", "address"}:
        return f"{parts[0]}:{parts[1]}"[:64]
    return parts[0][:64]


class RateLimiter(Protocol):
    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool: ...


async def allow_rate_limit(
    limiter: Any,
    key: str,
    *,
    limit: int,
    window_seconds: float,
) -> bool:
    """Invoke a rate limiter without blocking the asyncio event loop."""
    allow_async = getattr(limiter, "allow_async", None)
    if callable(allow_async):
        allowed = bool(await allow_async(key, limit=limit, window_seconds=window_seconds))
    else:
        allowed = bool(
            await asyncio.to_thread(
                limiter.allow,
                key,
                limit=limit,
                window_seconds=window_seconds,
            )
        )
    if not allowed:
        METRICS.inc_rate_limit_rejection(_rate_limit_metric_bucket(key))
    return allowed


class SlidingWindowRateLimiter:
    _PRUNE_THRESHOLD = 1024

    def __init__(self) -> None:
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._key_windows: Dict[str, float] = {}
        self._lock = Lock()

    def _prune_stale_keys_locked(self, now: float) -> None:
        stale_keys = [
            existing_key
            for existing_key, existing_events in self._events.items()
            if not existing_events
            or existing_events[-1] <= now - self._key_windows.get(existing_key, 0.0)
        ]
        for stale_key in stale_keys:
            self._events.pop(stale_key, None)
            self._key_windows.pop(stale_key, None)

    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        if limit <= 0 or window_seconds <= 0:
            return False
        now = monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if len(self._events) > self._PRUNE_THRESHOLD:
                self._prune_stale_keys_locked(now)
            events = self._events[key]
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                self._key_windows[key] = max(self._key_windows.get(key, 0.0), window_seconds)
                return False
            events.append(now)
            self._key_windows[key] = max(self._key_windows.get(key, 0.0), window_seconds)
            return True

    async def allow_async(self, key: str, *, limit: int, window_seconds: float) -> bool:
        return self.allow(key, limit=limit, window_seconds=window_seconds)

    async def ping_async(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class RedisSlidingWindowRateLimiter:
    """Atomic shared sliding window backed by Redis sorted sets."""

    _ALLOW_SCRIPT = """
local key = KEYS[1]
local cutoff = tonumber(ARGV[1])
local now = tonumber(ARGV[2])
local member = ARGV[3]
local limit = tonumber(ARGV[4])
local ttl = tonumber(ARGV[5])
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  redis.call('PEXPIRE', key, ttl)
  return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, ttl)
return 1
"""

    def __init__(self, redis_url: str) -> None:
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - guarded by deployment tests
            raise RuntimeError("Redis 限流已启用，但未安装 redis Python 包") from exc
        self._redis_url = redis_url
        self._redis = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self._script = self._redis.register_script(self._ALLOW_SCRIPT)
        self._redis.ping()
        self._async_loop: asyncio.AbstractEventLoop | None = None
        self._async_redis: Any = None
        self._async_script: Any = None

    def _get_async_clients(self) -> tuple[Any, Any]:
        import redis.asyncio as redis_async

        loop = asyncio.get_running_loop()
        if self._async_redis is None or self._async_loop is not loop:
            self._async_redis = redis_async.Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
            self._async_script = self._async_redis.register_script(self._ALLOW_SCRIPT)
            self._async_loop = loop
        return self._async_redis, self._async_script

    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        if limit <= 0 or window_seconds <= 0:
            return False
        now_ms = time_ns() // 1_000_000
        window_ms = max(1, int(window_seconds * 1000))
        member = f"{now_ms}:{time_ns()}:{uuid.uuid4().hex[:8]}"
        redis_key = f"noa:rate-limit:{key}"
        try:
            result = self._script(
                keys=[redis_key],
                args=[now_ms - window_ms, now_ms, member, limit, window_ms],
            )
            return bool(int(result))
        except Exception:
            # Authentication and transaction boundaries fail closed if the
            # shared limiter is unavailable; do not silently bypass controls.
            return False

    async def allow_async(self, key: str, *, limit: int, window_seconds: float) -> bool:
        if limit <= 0 or window_seconds <= 0:
            return False
        if not getattr(self, "_redis_url", None):
            return await asyncio.to_thread(
                self.allow,
                key,
                limit=limit,
                window_seconds=window_seconds,
            )
        now_ms = time_ns() // 1_000_000
        window_ms = max(1, int(window_seconds * 1000))
        member = f"{now_ms}:{time_ns()}:{uuid.uuid4().hex[:8]}"
        redis_key = f"noa:rate-limit:{key}"
        try:
            _, script = self._get_async_clients()
            result = await script(
                keys=[redis_key],
                args=[now_ms - window_ms, now_ms, member, limit, window_ms],
            )
            return bool(int(result))
        except Exception:
            # Authentication and transaction boundaries fail closed if the
            # shared limiter is unavailable; do not silently bypass controls.
            return False

    async def ping_async(self) -> bool:
        if not getattr(self, "_redis_url", None):
            return False
        try:
            client, _ = self._get_async_clients()
            return bool(await client.ping())
        except Exception:
            return False

    async def aclose(self) -> None:
        async_client = getattr(self, "_async_redis", None)
        if async_client is not None:
            try:
                await async_client.aclose()
            except Exception:
                pass
            self._async_redis = None
            self._async_script = None
            self._async_loop = None
        sync_client = getattr(self, "_redis", None)
        if sync_client is not None:
            try:
                sync_client.close()
            except Exception:
                pass

    def close(self) -> None:
        sync_client = getattr(self, "_redis", None)
        if sync_client is not None:
            try:
                sync_client.close()
            except Exception:
                pass


def create_rate_limiter() -> RateLimiter:
    redis_url = os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    environment = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    if redis_url:
        return RedisSlidingWindowRateLimiter(redis_url)
    if environment in {"production", "prod"}:
        raise RuntimeError("生产环境必须配置 RATE_LIMIT_REDIS_URL 以启用共享限流")
    return SlidingWindowRateLimiter()
