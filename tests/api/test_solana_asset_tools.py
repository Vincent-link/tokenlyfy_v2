from __future__ import annotations

import json
import threading
import time

import httpx
import pytest

from hello_agents.trading.tools.solana_assets import (
    CompareSolanaTokensTool,
    DiscoverSolanaAssetsTool,
    InspectSolanaTokenRiskTool,
    clear_solana_asset_cache,
)


@pytest.fixture(autouse=True)
def _reset_solana_asset_cache():
    clear_solana_asset_cache()
    yield
    clear_solana_asset_cache()


def _token(
    mint: str,
    symbol: str,
    name: str,
    *,
    verified: bool = False,
    liquidity: float = 1_000,
) -> dict:
    return {
        "id": mint,
        "symbol": symbol,
        "name": name,
        "decimals": 6,
        "isVerified": verified,
        "liquidity": liquidity,
        "holderCount": 100,
        "audit": {
            "mintAuthorityDisabled": True,
            "freezeAuthorityDisabled": True,
        },
    }


def test_risk_tool_resolves_unique_verified_exact_symbol(monkeypatch):
    rows = [
        _token("A" * 32, "ZEC", "Zcash", verified=True, liquidity=4_500_000),
        _token("B" * 32, "ZEC", "Zcash", liquidity=3_000),
        _token("C" * 32, "ZEC", "zero effort coin", liquidity=2_000),
    ]
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: rows)

    result = json.loads(tool.run({"token": "ZEC"}))

    assert result["ok"] is True
    assert result["token"]["mint"] == "A" * 32
    assert result["token"]["verified"] is True
    assert result["resolution"]["method"] == "verified_exact_symbol"
    assert result["resolution"]["candidate_count"] == 3


def test_risk_tool_does_not_guess_between_equally_credible_symbols(monkeypatch):
    rows = [
        _token("A" * 32, "SAME", "Same One", verified=True),
        _token("B" * 32, "SAME", "Same Two", verified=True),
    ]
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: rows)

    result = json.loads(tool.run({"token": "SAME"}))

    assert result["ok"] is False
    assert result["code"] == "AMBIGUOUS_TOKEN"
    assert [row["mint"] for row in result["candidates"]] == ["A" * 32, "B" * 32]


def test_risk_tool_full_mint_requires_exact_match(monkeypatch):
    requested_mint = "D" * 32
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(
        tool,
        "_get",
        lambda _path, _params=None: [_token("E" * 32, requested_mint, "Lookalike")],
    )

    result = json.loads(tool.run({"token": requested_mint}))

    assert result["ok"] is False
    assert result["code"] == "TOKEN_NOT_FOUND"


def test_risk_tool_accepts_legacy_mint_parameter(monkeypatch):
    mint = "F" * 32
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: [_token(mint, "TOK", "Token")])

    result = json.loads(tool.run({"mint": mint}))

    assert result["ok"] is True
    assert result["resolution"]["method"] == "exact_mint"


def test_risk_tool_returns_structured_not_found(monkeypatch):
    tool = InspectSolanaTokenRiskTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: [])

    result = json.loads(tool.run({"token": "UNKNOWN"}))

    assert result == {
        "ok": False,
        "code": "TOKEN_NOT_FOUND",
        "error": "Jupiter Tokens V2 未找到匹配的 Solana token",
        "query": "UNKNOWN",
    }


class _MockHttpResponse:
    def __init__(self, status_code: int, payload=None, headers=None, url="https://api.jup.ag/tokens/v2/search"):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self._url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", self._url)
            resp = httpx.Response(self.status_code, headers=self.headers, request=req)
            raise httpx.HTTPStatusError(f"HTTP {self.status_code}", request=req, response=resp)

    def json(self):
        return self._payload


def test_asset_tools_share_cache_across_instances_and_isolate_mutations(monkeypatch):
    monkeypatch.setenv("SOLANA_SEARCH_CACHE_TTL_SECONDS", "30")
    monkeypatch.setenv("SOLANA_DISCOVERY_CACHE_TTL_SECONDS", "45")
    calls = []

    mint_a = "A" * 32
    mint_b = "B" * 32

    def fake_get(url, params=None, **_kwargs):
        calls.append((url, dict(params or {})))
        if url.endswith("/search"):
            q = (params or {}).get("query", "")
            if "," in q:
                return _MockHttpResponse(
                    200,
                    [_token(mint_a, "AAA", "Token A"), _token(mint_b, "BBB", "Token B")],
                    url=url,
                )
            return _MockHttpResponse(200, [_token(mint_a, "BONK", "Bonk")], url=url)
        return _MockHttpResponse(200, [_token(mint_a, "SOL", "Solana", verified=True, liquidity=100_000)], url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", fake_get)

    # 1. InspectSolanaTokenRiskTool shares case-folded search cache across instances & copies output.
    first_raw = InspectSolanaTokenRiskTool()._get("search", {"query": "BONK"})
    first_raw[0]["symbol"] = "MUTATED"
    second_raw = InspectSolanaTokenRiskTool()._get("search", {"query": "bonk"})
    assert len(calls) == 1
    assert second_raw[0]["symbol"] == "BONK"

    # 2. CompareSolanaTokensTool canonicalizes mint ordering cleanly in shared cache.
    res1 = json.loads(CompareSolanaTokensTool().run({"mints": f"{mint_a},{mint_b}"}))
    res2 = json.loads(CompareSolanaTokensTool().run({"mints": f"{mint_b},{mint_a}"}))
    assert len(calls) == 2
    assert {t["mint"] for t in res1["tokens"]} == {mint_a, mint_b}
    assert {t["mint"] for t in res2["tokens"]} == {mint_a, mint_b}

    # 3. DiscoverSolanaAssetsTool shares category cache across separate instances.
    d1 = json.loads(DiscoverSolanaAssetsTool().run({"category": "toporganicscore", "interval": "1h", "limit": 1}))
    d2 = json.loads(DiscoverSolanaAssetsTool().run({"category": "toporganicscore", "interval": "1h", "limit": 1}))
    assert len(calls) == 3
    assert len(d1["candidates"]) == 1 and len(d2["candidates"]) == 1


def test_asset_tool_concurrent_threads_singleflight_and_failure_propagation(monkeypatch):
    monkeypatch.setenv("SOLANA_SEARCH_CACHE_TTL_SECONDS", "30")
    monkeypatch.delenv("JUPITER_READ_429_RETRIES", raising=False)
    calls = 0
    started = threading.Event()
    release = threading.Event()
    mode = "ok"

    def fake_get(url, params=None, **_kwargs):
        nonlocal calls
        calls += 1
        if mode == "ok":
            started.set()
            assert release.wait(timeout=5)
            return _MockHttpResponse(200, [_token("J" * 32, "JUP", "Jupiter", verified=True)], url=url)
        started.set()
        assert release.wait(timeout=5)
        return _MockHttpResponse(429, None, url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", fake_get)

    results = []
    errors = []

    def worker_ok():
        results.append(InspectSolanaTokenRiskTool()._get("search", {"query": "JUP"}))

    t1 = threading.Thread(target=worker_ok)
    t2 = threading.Thread(target=worker_ok)
    t1.start()
    assert started.wait(timeout=5)
    t2.start()
    time.sleep(0.05)
    release.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert calls == 1
    assert len(results) == 2
    assert results[0][0]["symbol"] == "JUP" and results[1][0]["symbol"] == "JUP"

    # Error propagation across concurrent leader & waiter, followed by recovery.
    clear_solana_asset_cache()
    calls = 0
    mode = "err"
    started.clear()
    release.clear()

    def worker_err():
        try:
            InspectSolanaTokenRiskTool()._get("search", {"query": "FAIL"})
        except RuntimeError as exc:
            errors.append(str(exc))

    t3 = threading.Thread(target=worker_err)
    t4 = threading.Thread(target=worker_err)
    t3.start()
    assert started.wait(timeout=5)
    t4.start()
    time.sleep(0.05)
    release.set()
    t3.join(timeout=5)
    t4.join(timeout=5)

    assert calls == 1
    assert len(errors) == 2
    assert all("HTTP 429" in msg for msg in errors)

    # Fresh request after error executes again instead of caching failure.
    mode = "ok"
    release.set()
    recovered = InspectSolanaTokenRiskTool()._get("search", {"query": "FAIL"})
    assert calls == 2
    assert recovered[0]["symbol"] == "JUP"


def test_asset_tool_429_suppression_retry_after_and_503_retries(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.time.sleep", lambda s: sleeps.append(s))

    # 1. Default JUPITER_READ_429_RETRIES=0 fails fast on 429 without retry or sleep.
    monkeypatch.setenv("JUPITER_READ_RETRIES", "2")
    monkeypatch.delenv("JUPITER_READ_429_RETRIES", raising=False)
    calls = 0

    def always_429(url, **_kwargs):
        nonlocal calls
        calls += 1
        return _MockHttpResponse(429, None, url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", always_429)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        InspectSolanaTokenRiskTool()._get("search", {"query": "R1"})
    assert calls == 1
    assert sleeps == []

    # 2. Explicit JUPITER_READ_429_RETRIES=1 with Retry-After: 0.1 sleeps 0.1 and succeeds.
    clear_solana_asset_cache()
    monkeypatch.setenv("JUPITER_READ_429_RETRIES", "1")
    calls = 0

    def recoverable_429(url, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _MockHttpResponse(429, None, headers={"Retry-After": "0.1"}, url=url)
        return _MockHttpResponse(200, [_token("A" * 32, "OK", "OK")], url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", recoverable_429)
    ok_rows = InspectSolanaTokenRiskTool()._get("search", {"query": "R2"})
    assert calls == 2
    assert sleeps == [0.1]
    assert ok_rows[0]["symbol"] == "OK"

    # 3. Retry-After larger than max_wait (e.g. 30s) fails fast on 1st attempt without sleeping.
    clear_solana_asset_cache()
    sleeps.clear()
    calls = 0

    def long_retry_after_429(url, **_kwargs):
        nonlocal calls
        calls += 1
        return _MockHttpResponse(429, None, headers={"Retry-After": "30"}, url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", long_retry_after_429)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        InspectSolanaTokenRiskTool()._get("search", {"query": "R3"})
    assert calls == 1
    assert sleeps == []

    # 4. 503 still retries up to JUPITER_READ_RETRIES + 1 times.
    clear_solana_asset_cache()
    sleeps.clear()
    calls = 0

    def always_503(url, **_kwargs):
        nonlocal calls
        calls += 1
        return _MockHttpResponse(503, None, url=url)

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", always_503)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        InspectSolanaTokenRiskTool()._get("search", {"query": "R4"})
    assert calls == 3
    assert len(sleeps) == 2
