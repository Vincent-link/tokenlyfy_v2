import asyncio
import json
from pathlib import Path
import time

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.routers.solana_trading import (
    FRONTEND_DISCOVERY_TIMEOUT_SECONDS,
    FRONTEND_QUOTE_TIMEOUT_SECONDS,
    SERVER_DEADLINE_SAFETY_MARGIN_SECONDS,
    configured_discovery_timeout_seconds,
    configured_quote_request_budget,
    configured_quote_timeout_seconds,
    build_solana_trading_router,
    discovery_operation_with_timeout,
    lookup_auth_session,
    quote_operation_with_deadline,
    _error,
)
from hello_agents.solana_trading.errors import TradingPolicyError
from hello_agents.solana_trading.jupiter import JupiterError
from hello_agents.solana_trading.models import DiscoveryCandidate, SolanaToken, TokenRiskAssessment
from hello_agents.solana_trading.service import SolanaTradingService
from hello_agents.solana_trading.storage import TradeIntentStore


@pytest.mark.parametrize(
    ("upstream_status", "upstream_code", "expected_status", "expected_message"),
    [
        (401, "UPSTREAM_ERROR", 502, "上游服务暂时不可用，请稍后重试"),
        (429, "UPSTREAM_RATE_LIMITED", 429, "上游服务请求过于频繁，请稍后重试"),
        (504, "UPSTREAM_TIMEOUT", 504, "上游服务响应超时，请稍后重试"),
        (
            400,
            "JUPITER_QUOTES_UNAVAILABLE",
            422,
            "当前交易对暂时无法获取可执行报价，请稍后刷新或调整数量",
        ),
    ],
)
def test_upstream_errors_are_stable_and_do_not_leak_provider_details(
    upstream_status, upstream_code, expected_status, expected_message
):
    response = _error(
        JupiterError(
            "provider-secret-diagnostic",
            status_code=upstream_status,
            code=upstream_code,
        )
    )
    payload = json.loads(response.body)

    assert response.status_code == expected_status
    assert payload["error"] == expected_message
    assert "provider-secret-diagnostic" not in response.body.decode("utf-8")


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code", "expected_message"),
    [
        (
            ValueError("wallet=private-address"),
            400,
            "REQUEST_INVALID",
            "请求参数无效，请检查后重试",
        ),
        (
            RuntimeError("provider-key=do-not-expose"),
            500,
            "INTERNAL_ERROR",
            "服务暂时不可用，请稍后重试",
        ),
    ],
)
def test_non_policy_errors_never_expose_exception_text(
    error, expected_status, expected_code, expected_message
):
    response = _error(error)
    payload = json.loads(response.body)

    assert response.status_code == expected_status
    assert payload["code"] == expected_code
    assert payload["error"] == expected_message
    assert str(error) not in response.body.decode("utf-8")


def test_public_endpoint_returns_structured_generic_error_without_secret():
    secret = "upstream-token=do-not-expose"

    class AuthStore:
        pass

    class FailingService:
        async def search(self, _query, *, limit):
            assert limit == 20
            raise RuntimeError(secret)

    app = FastAPI()
    app.include_router(build_solana_trading_router(FailingService(), AuthStore()))

    async def run():
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/trading/solana/tokens/search?q=SOL")

        assert response.status_code == 500
        assert response.json() == {
            "ok": False,
            "code": "INTERNAL_ERROR",
            "error": "服务暂时不可用，请稍后重试",
            "retryable": True,
        }
        assert secret not in response.text

    asyncio.run(run())


def test_quote_timeout_stays_inside_browser_deadline(monkeypatch):
    monkeypatch.setenv("SOLANA_QUOTE_TIMEOUT_SECONDS", "8")
    monkeypatch.setenv("SOLANA_AUTH_TIMEOUT_SECONDS", "1.25")
    budget = configured_quote_request_budget()
    assert configured_quote_timeout_seconds() == 8.0
    assert budget.auth_seconds == 1.25
    assert (
        budget.total_seconds
        <= FRONTEND_QUOTE_TIMEOUT_SECONDS - SERVER_DEADLINE_SAFETY_MARGIN_SECONDS
    )


def test_discovery_timeout_stays_inside_browser_deadline(monkeypatch):
    monkeypatch.setenv("SOLANA_DISCOVERY_TIMEOUT_SECONDS", "6")
    timeout = configured_discovery_timeout_seconds()
    assert timeout == 6.0
    assert (
        timeout
        <= FRONTEND_DISCOVERY_TIMEOUT_SECONDS - SERVER_DEADLINE_SAFETY_MARGIN_SECONDS
    )


@pytest.mark.parametrize("value", ["8", "30", "not-a-number", "nan", "0", "-1"])
def test_invalid_discovery_timeout_fails_closed(monkeypatch, value):
    monkeypatch.setenv("SOLANA_DISCOVERY_TIMEOUT_SECONDS", value)
    with pytest.raises(RuntimeError, match="SOLANA_DISCOVERY_TIMEOUT_SECONDS"):
        configured_discovery_timeout_seconds()


def test_discovery_deadline_cancels_upstream_with_structured_error():
    async def run():
        cancelled = False

        async def slow_discovery():
            nonlocal cancelled
            try:
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                cancelled = True
                raise

        with pytest.raises(TradingPolicyError) as caught:
            await discovery_operation_with_timeout(
                slow_discovery,
                timeout_seconds=0.02,
            )
        assert caught.value.code == "UPSTREAM_TIMEOUT"
        assert caught.value.http_status == 504
        assert caught.value.retryable is True
        assert caught.value.details == {
            "provider": "jupiter",
            "operation": "discovery",
            "timeout_seconds": 0.02,
        }
        assert cancelled is True

    asyncio.run(run())


@pytest.mark.parametrize("value", ["10", "30", "not-a-number", "nan", "0", "-1"])
def test_invalid_quote_timeout_fails_closed(monkeypatch, value):
    monkeypatch.setenv("SOLANA_QUOTE_TIMEOUT_SECONDS", value)
    with pytest.raises(RuntimeError, match="SOLANA_QUOTE_TIMEOUT_SECONDS"):
        configured_quote_request_budget()


def test_auth_budget_must_fit_inside_total_request_budget(monkeypatch):
    monkeypatch.setenv("SOLANA_QUOTE_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("SOLANA_AUTH_TIMEOUT_SECONDS", "2")
    with pytest.raises(RuntimeError, match="SOLANA_AUTH_TIMEOUT_SECONDS"):
        configured_quote_request_budget()


def test_slow_legacy_auth_lookup_is_off_event_loop_and_bounded():
    class SlowAuthStore:
        def get_session(self, _token):
            time.sleep(0.2)
            return {"user_id": "user", "address": "wallet"}

    async def run():
        ticked = False

        async def tick():
            nonlocal ticked
            await asyncio.sleep(0.01)
            ticked = True

        tick_task = asyncio.create_task(tick())
        with pytest.raises(TimeoutError):
            await lookup_auth_session(SlowAuthStore(), "token", timeout_seconds=0.05)
        await tick_task
        assert ticked is True

    asyncio.run(run())


def test_concurrent_auth_lookups_do_not_serialize_the_event_loop():
    class SlowAuthStore:
        def get_session(self, token):
            time.sleep(0.12)
            return {"user_id": token, "address": "wallet"}

    async def run():
        started = time.monotonic()
        first, second = await asyncio.gather(
            lookup_auth_session(SlowAuthStore(), "one", timeout_seconds=0.5),
            lookup_auth_session(SlowAuthStore(), "two", timeout_seconds=0.5),
        )
        elapsed = time.monotonic() - started
        assert first["user_id"] == "one"
        assert second["user_id"] == "two"
        assert elapsed < 0.22

    asyncio.run(run())


def test_quote_deadline_cancels_upstream_and_returns_structured_timeout():
    cancelled = False

    async def slow_quote():
        nonlocal cancelled
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled = True
            raise

    async def run():
        loop = asyncio.get_running_loop()
        with pytest.raises(TradingPolicyError) as caught:
            await quote_operation_with_deadline(
                slow_quote,
                deadline=loop.time() + 0.03,
                timeout_seconds=0.03,
            )
        assert caught.value.code == "UPSTREAM_TIMEOUT"
        assert caught.value.http_status == 504
        assert cancelled is True

    asyncio.run(run())


def test_expired_quote_deadline_does_not_start_upstream_work():
    started = False

    async def quote():
        nonlocal started
        started = True

    async def run():
        loop = asyncio.get_running_loop()
        with pytest.raises(TradingPolicyError, match="超时"):
            await quote_operation_with_deadline(
                quote,
                deadline=loop.time() - 1,
                timeout_seconds=8,
            )
        assert started is False

    asyncio.run(run())


def test_caller_cancellation_is_not_relabelled_as_timeout():
    cancelled = False

    async def quote():
        nonlocal cancelled
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled = True
            raise

    async def run():
        loop = asyncio.get_running_loop()
        task = asyncio.create_task(
            quote_operation_with_deadline(
                quote,
                deadline=loop.time() + 5,
                timeout_seconds=5,
            )
        )
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled is True

    asyncio.run(run())


def test_preview_uses_one_auth_lookup_and_one_end_to_end_deadline(monkeypatch):
    monkeypatch.setenv("SOLANA_QUOTE_TIMEOUT_SECONDS", "0.10")
    monkeypatch.setenv("SOLANA_AUTH_TIMEOUT_SECONDS", "0.08")

    class SlowAuthStore:
        calls = 0

        def get_session(self, _token):
            self.calls += 1
            time.sleep(0.06)
            return {"user_id": "user", "address": "wallet"}

    class SlowService:
        cancelled = False

        async def preview(self, _payload, *, wallet_address):
            assert wallet_address == "wallet"
            try:
                await asyncio.sleep(0.08)
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    auth_store = SlowAuthStore()
    service = SlowService()
    app = FastAPI()
    app.include_router(build_solana_trading_router(service, auth_store))

    async def run():
        started = time.monotonic()
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/trading/solana/swap/preview",
                headers={"Authorization": "Bearer token"},
                json={
                    "inputMint": "So11111111111111111111111111111111111111112",
                    "outputMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                    "amount": "1000000",
                },
            )
        elapsed = time.monotonic() - started
        assert response.status_code == 504
        assert response.json()["code"] == "UPSTREAM_TIMEOUT"
        # Generous scheduler allowance: the correctness assertion is the 504
        # after auth consumed part of the single budget, not a micro-benchmark.
        assert elapsed < 0.30
        assert auth_store.calls == 1
        assert service.cancelled is True

    asyncio.run(run())


def test_prepare_preserves_structured_sol_reserve_error_contract():
    class AuthStore:
        def get_session(self, _token):
            return {"user_id": "user-1", "address": "wallet-1"}

    class ReserveFailingService:
        async def prepare_order(self, *, user_id, wallet_address, request):
            assert user_id == "user-1"
            assert wallet_address == "wallet-1"
            assert request.amount == "10000000"
            raise TradingPolicyError(
                "SOL 可用余额不足以同时支付兑换数量和交易所需费用",
                code="INSUFFICIENT_SOL_RESERVE",
                details={
                    "asset": "SOL",
                    "requested": "0.01",
                    "available": "0.012961986",
                    "can_adjust_amount": True,
                    "provider": "jupiter",
                },
            )

    app = FastAPI()
    app.include_router(build_solana_trading_router(ReserveFailingService(), AuthStore()))

    async def run():
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post(
                "/trading/solana/swap/prepare",
                headers={"Authorization": "Bearer token"},
                json={
                    "inputMint": "So11111111111111111111111111111111111111112",
                    "outputMint": "6GmAFSYs4gk3FDao5FzzySQpPZaWsa4rUJHacpMpUNgx",
                    "amount": "10000000",
                    "slippageBps": 100,
                },
            )

        assert response.status_code == 400
        assert response.json() == {
            "ok": False,
            "code": "INSUFFICIENT_SOL_RESERVE",
            "error": "SOL 可用余额不足以同时支付兑换数量和交易所需费用",
            "retryable": False,
            "details": {
                "asset": "SOL",
                "requested": "0.01",
                "available": "0.012961986",
                "can_adjust_amount": True,
                "provider": "jupiter",
            },
        }

    asyncio.run(run())


def _fake_jupiter_row(mint: str, symbol: str) -> dict:
    return {
        "id": mint,
        "symbol": symbol,
        "name": symbol,
        "decimals": 6,
        "isVerified": True,
        "holderCount": 50_000,
        "organicScore": 90,
        "liquidity": 5_000_000,
        "firstPool": {"createdAt": "2022-01-01T00:00:00Z"},
        "audit": {
            "mintAuthorityDisabled": True,
            "freezeAuthorityDisabled": True,
            "topHoldersPercentage": 10,
        },
        "stats24h": {"buyVolume": 1_000_000, "sellVolume": 900_000},
    }


def _make_discovery_service(db_dir: Path, client) -> SolanaTradingService:
    db_dir.mkdir(parents=True, exist_ok=True)
    storage = TradingStorage(db_path=str(db_dir / "discover-rate-limits.db"), migrate_json=False)
    return SolanaTradingService(client, TradeIntentStore(storage), semantic_validation_available=False)


def test_discover_split_rate_limits_and_singleflight_coalescing(tmp_path: Path, monkeypatch):
    class CountingDiscoveryClient:
        def __init__(self) -> None:
            self.calls = 0
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.gate = False

        async def category(self, category: str, interval: str, limit: int):
            self.calls += 1
            if self.gate:
                self.started.set()
                await self.release.wait()
            return [_fake_jupiter_row("So11111111111111111111111111111111111111112", f"SOL-{category}")]

    async def run() -> None:
        # Case 1: 2 distinct cold categories hit miss limit; 3rd cold fails 429, warm succeeds.
        monkeypatch.setenv("SOLANA_DISCOVERY_CACHE_TTL_SECONDS", "60")
        monkeypatch.setenv("SOLANA_DISCOVERY_RATE_LIMIT_IP", "2")
        monkeypatch.setenv("SOLANA_DISCOVERY_CACHED_RATE_LIMIT_IP", "10")
        client1 = CountingDiscoveryClient()
        app1 = FastAPI()
        app1.include_router(build_solana_trading_router(_make_discovery_service(tmp_path / "case1", client1), object()))

        async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as http_client:
            r1 = await http_client.get("/trading/solana/discover?category=toporganicscore&interval=1h&limit=10")
            r2 = await http_client.get("/trading/solana/discover?category=toptraded&interval=1h&limit=10")
            r3 = await http_client.get("/trading/solana/discover?category=toptrending&interval=1h&limit=10")
            r4 = await http_client.get("/trading/solana/discover?category=toporganicscore&interval=1h&limit=10")

        assert r1.status_code == 200 and r1.json()["cached"] is False
        assert r2.status_code == 200 and r2.json()["cached"] is False
        assert r3.status_code == 429 and r3.json()["code"] == "RATE_LIMITED"
        assert r4.status_code == 200 and r4.json()["cached"] is True
        assert client1.calls == 2

        # Case 2: 1 cold + 3 warm succeed under cached limit 4; 5th (even warm) hits 429.
        monkeypatch.setenv("SOLANA_DISCOVERY_RATE_LIMIT_IP", "1")
        monkeypatch.setenv("SOLANA_DISCOVERY_CACHED_RATE_LIMIT_IP", "4")
        client2 = CountingDiscoveryClient()
        app2 = FastAPI()
        app2.include_router(build_solana_trading_router(_make_discovery_service(tmp_path / "case2", client2), object()))

        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as http_client:
            responses = [
                await http_client.get("/trading/solana/discover?category=toporganicscore&interval=1h&limit=10")
                for _ in range(5)
            ]
        assert [resp.status_code for resp in responses] == [200, 200, 200, 200, 429]
        assert responses[4].json()["code"] == "RATE_LIMITED"
        assert client2.calls == 1

        # Case 3: In-flight coalescing bypasses miss limit so 4 concurrent cold calls succeed with 1 upstream call.
        monkeypatch.setenv("SOLANA_DISCOVERY_RATE_LIMIT_IP", "1")
        monkeypatch.setenv("SOLANA_DISCOVERY_CACHED_RATE_LIMIT_IP", "10")
        client3 = CountingDiscoveryClient()
        client3.gate = True
        app3 = FastAPI()
        app3.include_router(build_solana_trading_router(_make_discovery_service(tmp_path / "case3", client3), object()))

        async with AsyncClient(transport=ASGITransport(app=app3), base_url="http://test") as http_client:
            first_task = asyncio.create_task(
                http_client.get("/trading/solana/discover?category=toporganicscore&interval=1h&limit=10")
            )
            await client3.started.wait()
            others = [
                asyncio.create_task(
                    http_client.get("/trading/solana/discover?category=toporganicscore&interval=1h&limit=10")
                )
                for _ in range(3)
            ]
            await asyncio.sleep(0)
            client3.release.set()
            concurrent_responses = await asyncio.gather(first_task, *others)

        assert all(resp.status_code == 200 for resp in concurrent_responses)
        assert client3.calls == 1

        # Case 4: Minimal stub service without get_cached_discovery/has_inflight_discovery respects miss limit=1.
        monkeypatch.setenv("SOLANA_DISCOVERY_RATE_LIMIT_IP", "1")
        monkeypatch.setenv("SOLANA_DISCOVERY_CACHED_RATE_LIMIT_IP", "10")

        class MinimalStubService:
            def __init__(self) -> None:
                self.calls = 0

            async def discover(self, *, category: str, interval: str, limit: int):
                del category, interval, limit
                self.calls += 1
                token = SolanaToken.from_jupiter(
                    _fake_jupiter_row("So11111111111111111111111111111111111111112", "SOL")
                )
                risk = TokenRiskAssessment(
                    score=95,
                    level="low",
                    eligible_for_discovery=True,
                    eligible_for_swap=True,
                )
                return [DiscoveryCandidate(token=token, risk=risk, rationale=["liquid"])]

        stub = MinimalStubService()
        app4 = FastAPI()
        app4.include_router(build_solana_trading_router(stub, object()))
        async with AsyncClient(transport=ASGITransport(app=app4), base_url="http://test") as http_client:
            first = await http_client.get("/trading/solana/discover")
            second = await http_client.get("/trading/solana/discover")
        assert first.status_code == 200
        assert second.status_code == 429 and second.json()["code"] == "RATE_LIMITED"
        assert stub.calls == 1

    asyncio.run(run())
