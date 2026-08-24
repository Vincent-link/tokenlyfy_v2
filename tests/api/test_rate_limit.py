from hello_agents.api.rate_limit import SlidingWindowRateLimiter


def test_sliding_window_rate_limiter_is_keyed_and_bounded():
    limiter = SlidingWindowRateLimiter()
    assert limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert not limiter.allow("wallet-a", limit=2, window_seconds=60)
    assert limiter.allow("wallet-b", limit=2, window_seconds=60)
