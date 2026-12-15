from concurrent.futures import ThreadPoolExecutor
import os
import uuid

import pytest

from hello_agents.api import rate_limit as rate_limit_module
from hello_agents.api.rate_limit import (
    RedisSlidingWindowRateLimiter,
    SlidingWindowRateLimiter,
    create_rate_limiter,
)


def test_sliding_window_rate_limiter_is_keyed_and_bounded():
    limiter = SlidingWindowRateLimiter()
    assert limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert not limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert limiter.allow("wallet-b", limit=2, window_seconds=60)


def test_production_rate_limiter_fails_closed_without_redis(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    with pytest.raises(RuntimeError, match="RATE_LIMIT_REDIS_URL"):
        create_rate_limiter()


def test_sliding_window_allows_requests_again_after_window(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(rate_limit_module, "monotonic", lambda: now[0])
    limiter = SlidingWindowRateLimiter()
    assert limiter.allow("wallet", limit=1, window_seconds=10)
    assert not limiter.allow("wallet", limit=1, window_seconds=10)

    now[0] = 110.0
    assert limiter.allow("wallet", limit=1, window_seconds=10)


def test_sliding_window_is_atomic_under_concurrency():
    limiter = SlidingWindowRateLimiter()
    with ThreadPoolExecutor(max_workers=16) as executor:
        results = list(
            executor.map(
                lambda _index: limiter.allow("same-wallet", limit=5, window_seconds=60),
                range(50),
            )
        )
    assert results.count(True) == 5
    assert results.count(False) == 45


@pytest.mark.parametrize(
    ("limit", "window_seconds"),
    [(0, 60), (-1, 60), (1, 0), (1, -1)],
)
def test_invalid_rate_limit_configuration_fails_closed(limit, window_seconds):
    limiter = SlidingWindowRateLimiter()
    assert not limiter.allow("wallet", limit=limit, window_seconds=window_seconds)


def test_redis_runtime_failure_fails_closed():
    limiter = RedisSlidingWindowRateLimiter.__new__(RedisSlidingWindowRateLimiter)

    def broken_script(**_kwargs):
        raise ConnectionError("redis unavailable")

    limiter._script = broken_script
    assert not limiter.allow("wallet", limit=2, window_seconds=60)


def test_factory_uses_redis_when_url_is_configured(monkeypatch):
    sentinel = object()
    captured = []
    monkeypatch.setenv("RATE_LIMIT_REDIS_URL", "redis://cache.test:6379/4")
    monkeypatch.setattr(
        rate_limit_module,
        "RedisSlidingWindowRateLimiter",
        lambda url: captured.append(url) or sentinel,
    )

    assert create_rate_limiter() is sentinel
    assert captured == ["redis://cache.test:6379/4"]


@pytest.mark.skipif(
    not os.getenv("TEST_REDIS_URL"),
    reason="set TEST_REDIS_URL to run the shared Redis integration test",
)
def test_two_redis_limiter_instances_share_the_same_budget():
    key = f"integration:{uuid.uuid4().hex}"
    first = RedisSlidingWindowRateLimiter(os.environ["TEST_REDIS_URL"])
    second = RedisSlidingWindowRateLimiter(os.environ["TEST_REDIS_URL"])

    assert first.allow(key, limit=2, window_seconds=60)
    assert second.allow(key, limit=2, window_seconds=60)
    assert not first.allow(key, limit=2, window_seconds=60)


def test_sliding_window_prunes_stale_keys_above_threshold(monkeypatch):
    import asyncio

    now = [100.0]
    monkeypatch.setattr(rate_limit_module, "monotonic", lambda: now[0])
    limiter = SlidingWindowRateLimiter()
    limiter._PRUNE_THRESHOLD = 4
    for idx in range(6):
        assert limiter.allow(f"k-{idx}", limit=1, window_seconds=10)
    now[0] = 120.0
    assert asyncio.run(
        rate_limit_module.allow_rate_limit(
            limiter, "fresh", limit=1, window_seconds=10
        )
    )
    assert list(limiter._events.keys()) == ["fresh"]


def test_allow_rate_limit_works_with_sync_only_custom_limiter():
    import asyncio

    class _SyncOnlyLimiter:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int, float]] = []

        def allow(self, key: str, *, limit: int, window_seconds: float) -> bool:
            self.calls.append((key, limit, window_seconds))
            return True

    custom = _SyncOnlyLimiter()
    assert asyncio.run(
        rate_limit_module.allow_rate_limit(custom, "k", limit=5, window_seconds=30)
    )
    assert custom.calls == [("k", 5, 30)]
