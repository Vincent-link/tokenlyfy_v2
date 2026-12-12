"""Rate limiters for local development and multi-worker production deployments."""

from __future__ import annotations

from collections import defaultdict, deque
import os
from threading import Lock
from time import monotonic, time_ns
from typing import Deque, Dict, Protocol


class RateLimiter(Protocol):
    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool: ...


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        if limit <= 0 or window_seconds <= 0:
            return False
        now = monotonic()
        cutoff = now - window_seconds
        with self._lock:
            events = self._events[key]
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(now)
            return True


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
        self._redis = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self._script = self._redis.register_script(self._ALLOW_SCRIPT)
        self._redis.ping()

    def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
        if limit <= 0 or window_seconds <= 0:
            return False
        now_ms = time_ns() // 1_000_000
        window_ms = max(1, int(window_seconds * 1000))
        member = f"{now_ms}:{time_ns()}"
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


def create_rate_limiter() -> RateLimiter:
    redis_url = os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    environment = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    if redis_url:
        return RedisSlidingWindowRateLimiter(redis_url)
    if environment in {"production", "prod"}:
        raise RuntimeError("生产环境必须配置 RATE_LIMIT_REDIS_URL 以启用共享限流")
    return SlidingWindowRateLimiter()
