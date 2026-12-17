"""Unit and API tests for the CoinGecko x Solana Long-Tail Execution Guard."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from hello_agents.api.app import create_app
from hello_agents.coingecko import (
    ATTRIBUTION_TEXT,
    CoinGeckoError,
    CoinGeckoOnchainClient,
    CoinGeckoPoolSnapshot,
    CoinGeckoTokenSecurity,
    CoinGeckoTokenSnapshot,
    OhlcvCandle,
    audit_execution_quality,
    build_thin_pool_trap_replay,
    compute_ohlcv_stats,
)
from hello_agents.coingecko.execution_audit import BONK_MINT, SOL_MINT, USDC_MINT
from hello_agents.solana_trading.risk import assess_long_tail_execution_risk
from hello_agents.trading.agent import _build_trading_registry
from hello_agents.trading.tools import AuditSolanaExecutionQualityTool


def _deep_token() -> CoinGeckoTokenSnapshot:
    return CoinGeckoTokenSnapshot(
        mint=USDC_MINT,
        symbol="USDC",
        name="USD Coin",
        decimals=6,
        price_usd=1.0,
        fdv_usd=40_000_000_000.0,
        total_reserve_usd=50_000_000.0,
        volume_24h_usd=120_000_000.0,
    )


def _deep_pool(now: datetime) -> CoinGeckoPoolSnapshot:
    return CoinGeckoPoolSnapshot(
        address="58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
        name="SOL / USDC",
        dex_id="raydium",
        reserve_usd=25_000_000.0,
        pool_created_at=now - timedelta(days=400),
        volume_1h_usd=4_500_000.0,
        volume_24h_usd=95_000_000.0,
        buys_24h=12_000,
        sells_24h=11_500,
        unique_traders_24h=8_400,
        base_token_price_usd=1.0,
    )


def _clean_security() -> CoinGeckoTokenSecurity:
    return CoinGeckoTokenSecurity(
        gt_score=92.0,
        holder_count=2_500_000,
        top_10_holders_pct=18.2,
        mint_authority_active=False,
        freeze_authority_active=False,
        is_honeypot=False,
        developer_holding_pct=0.0,
    )


def _calm_candles(now: datetime, price: float = 1.0) -> List[OhlcvCandle]:
    base = int((now - timedelta(hours=24)).timestamp())
    return [
        OhlcvCandle(
            timestamp=base + i * 3600,
            open=price,
            high=price * 1.001,
            low=price * 0.999,
            close=price * (1.0 + (0.0005 if i % 2 == 0 else -0.0004)),
            volume_usd=2_000_000.0,
        )
        for i in range(24)
    ]


def test_compute_ohlcv_stats_deterministic():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    base = int(now.timestamp())
    candles = [
        OhlcvCandle(timestamp=base, open=1.0, high=1.20, low=0.95, close=1.0, volume_usd=100.0),
        OhlcvCandle(timestamp=base + 3600, open=1.0, high=1.05, low=0.84, close=0.90, volume_usd=200.0),
        OhlcvCandle(timestamp=base + 7200, open=0.90, high=0.98, low=0.88, close=0.95, volume_usd=150.0),
    ]
    vol, dd, vwap = compute_ohlcv_stats(candles)
    assert vol is not None and vol > 0
    # Peak high 1.20 -> low 0.84 => (1.20 - 0.84)/1.20 = 30.0%
    assert dd == pytest.approx(30.0, abs=0.05)
    assert vwap is not None and 0.85 < vwap < 1.15
    assert compute_ohlcv_stats([]) == (None, None, None)


def test_audit_deep_major_pair_passes():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    # 1 SOL @ $160 -> ~159.92 USDC (+5 bps adverse vs $1.00 reference)
    jup_quote = {
        "router": "metis",
        "swapMode": "ExactIn",
        "outAmount": "159920000",
        "priceImpactPct": "0.02",
        "routePlan": [{"swapInfo": {"label": "Orca"}}],
    }
    audit = audit_execution_quality(
        input_mint=SOL_MINT,
        output_mint=USDC_MINT,
        amount_ui="1",
        amount_atomic="1000000000",
        input_price_usd=160.0,
        token=_deep_token(),
        pools=[_deep_pool(now)],
        security=_clean_security(),
        ohlcv_24h=_calm_candles(now),
        jupiter_quote=jup_quote,
        source_mode="live_coingecko",
        now=now,
    )
    assert audit.verdict == "pass"
    assert audit.risk_level == "low"
    assert audit.score >= 95
    assert audit.blockers == []
    assert audit.attribution == ATTRIBUTION_TEXT
    assert audit.metrics.quote_vs_coingecko_deviation_bps is not None
    assert abs(audit.metrics.quote_vs_coingecko_deviation_bps) < 20.0
    assert 30 <= audit.metrics.recommended_slippage_bps <= 60

    risk = assess_long_tail_execution_risk(audit)
    assert risk.eligible_for_swap is True
    assert risk.eligible_for_discovery is True
    assert risk.metrics["attribution"] == ATTRIBUTION_TEXT


def test_audit_blocks_adverse_quote_deviation_and_honeypot():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    # 1 SOL @ $160 -> only 150 USDC (+666.7 bps adverse vs $1.00 CoinGecko ref)
    bad_quote = {
        "router": "metis",
        "swapMode": "ExactIn",
        "outAmount": "150000000",
        "priceImpactPct": "1.2",
        "routePlan": [{"swapInfo": {"label": "Raydium"}}],
    }
    sec = _clean_security().model_copy(update={"is_honeypot": True})
    audit = audit_execution_quality(
        input_mint=SOL_MINT,
        output_mint=USDC_MINT,
        amount_ui="1",
        amount_atomic="1000000000",
        input_price_usd=160.0,
        token=_deep_token(),
        pools=[_deep_pool(now)],
        security=sec,
        ohlcv_24h=_calm_candles(now),
        jupiter_quote=bad_quote,
        now=now,
    )
    assert audit.verdict == "block"
    assert audit.risk_level == "critical"
    assert any("honeypot" in b.lower() for b in audit.blockers)
    assert any("bps" in b.lower() for b in audit.blockers)

    risk = assess_long_tail_execution_risk(audit)
    assert risk.eligible_for_swap is False


def test_audit_blocks_order_exceeding_five_percent_of_pool():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    pool = _deep_pool(now).model_copy(update={"reserve_usd": 40_000.0})
    # 20 SOL @ $160 = $3,200 => 8.0% of $40k pool -> hard blocker
    audit = audit_execution_quality(
        input_mint=SOL_MINT,
        output_mint=BONK_MINT,
        amount_ui="20",
        amount_atomic="20000000000",
        input_price_usd=160.0,
        token=_deep_token().model_copy(update={"mint": BONK_MINT, "symbol": "BONK"}),
        pools=[pool],
        security=_clean_security(),
        ohlcv_24h=_calm_candles(now),
        now=now,
    )
    assert audit.verdict == "block"
    assert audit.metrics.order_to_top_pool_pct == pytest.approx(8.0, abs=0.01)
    assert any("5% hard cap" in b for b in audit.blockers)


def test_thin_pool_trap_replay_is_deterministic_block():
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    audit = build_thin_pool_trap_replay(amount_ui="15", now=now)
    assert audit.mode == "offline_replay"
    assert audit.verdict == "block"
    assert audit.risk_level == "critical"
    assert audit.score < 35
    assert len(audit.blockers) >= 3
    assert audit.metrics.quote_vs_coingecko_deviation_bps is not None
    assert audit.metrics.quote_vs_coingecko_deviation_bps >= 500
    assert audit.attribution == ATTRIBUTION_TEXT


def test_coingecko_client_pro_headers_caching_and_secret_safety():
    calls: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert request.headers.get("x-cg-pro-api-key") == "CG-super-secret-key"
        if request.url.path.endswith("/error-token"):
            return httpx.Response(401, json={"error": "invalid key CG-super-secret-key"})
        return httpx.Response(
            200,
            json={
                "data": {
                    "attributes": {
                        "address": BONK_MINT,
                        "symbol": "BONK",
                        "name": "Bonk",
                        "decimals": 5,
                        "price_usd": "0.000002",
                        "total_reserve_in_usd": "1200000",
                        "volume_usd": {"h24": "250000"},
                    }
                }
            },
        )

    async def _run() -> None:
        client = CoinGeckoOnchainClient(
            api_key="CG-super-secret-key",
            tier="pro",
            cache_ttl_seconds=60,
            transport=httpx.MockTransport(handler),
        )
        try:
            assert client.source_mode == "live_coingecko"
            t1 = await client.fetch_token(BONK_MINT)
            t2 = await client.fetch_token(BONK_MINT)
            assert t1.symbol == "BONK"
            assert t2.price_usd == pytest.approx(2e-6)
            assert len(calls) == 1  # TTL cache hit

            with pytest.raises(CoinGeckoError) as exc_info:
                await client.fetch_token("error-token")
            assert "CG-super-secret-key" not in str(exc_info.value)
        finally:
            await client.aclose()

    asyncio.run(_run())


def test_agent_tool_opt_in_and_offline_scenario():
    registry = _build_trading_registry(allowed_tools={"audit_solana_execution_quality"})
    names = {s["function"]["name"] for s in registry.get_tool_schemas_openai()}
    assert names == {"audit_solana_execution_quality"}

    tool = AuditSolanaExecutionQualityTool()
    raw = tool.run({"output_mint": BONK_MINT, "amount": "15", "scenario": "thin_pool_trap"})
    parsed = json.loads(raw)
    assert parsed["ok"] is True
    assert parsed["verdict"] == "block"
    assert parsed["attribution"] == ATTRIBUTION_TEXT


def test_execution_audit_http_routes(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    app = create_app()

    # Inject a deterministic mocked CoinGecko client to verify the live route path
    # without external network calls in CI.
    def mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/tokens/{SOL_MINT}"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "address": SOL_MINT,
                            "symbol": "SOL",
                            "name": "Solana",
                            "decimals": 9,
                            "price_usd": "160.0",
                        }
                    }
                },
            )
        if path.endswith(f"/tokens/{BONK_MINT}"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "address": BONK_MINT,
                            "symbol": "BONK",
                            "name": "Bonk",
                            "decimals": 5,
                            "price_usd": "0.000002",
                            "fdv_usd": "180000000",
                            "total_reserve_in_usd": "1500000",
                            "volume_usd": {"h24": "310000"},
                        }
                    }
                },
            )
        if path.endswith(f"/tokens/{BONK_MINT}/pools"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "attributes": {
                                "address": "5zpyutJu9ee6jFymDGoK7F6S5Kczqtc9FomP3ueKuyA9",
                                "name": "BONK / SOL",
                                "reserve_in_usd": "420000",
                                "pool_created_at": "2026-05-01T00:00:00Z",
                                "volume_usd": {"h1": "12000", "h24": "180000"},
                                "price_change_percentage": {"h1": "0.4", "h24": "2.1"},
                                "transactions": {
                                    "h1": {"buys": 42, "sells": 38},
                                    "h24": {
                                        "buys": 1100,
                                        "sells": 980,
                                        "unique_traders": 640,
                                    },
                                },
                                "base_token_price_usd": "0.000002",
                            },
                            "relationships": {"dex": {"data": {"id": "orca", "type": "dex"}}},
                        }
                    ]
                },
            )
        if path.endswith(f"/tokens/{BONK_MINT}/info"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "gt_score": 76.5,
                            "holders": {
                                "count": 900000,
                                "distribution_percentage": {"top_10": "24.5"},
                            },
                            "mint_authority": "no",
                            "freeze_authority": "no",
                            "is_honeypot": False,
                            "coingecko_coin_id": "bonk",
                        }
                    }
                },
            )
        if "/ohlcv/hour" in path:
            base = 1797000000
            return httpx.Response(
                200,
                json={
                    "data": {
                        "attributes": {
                            "ohlcv_list": [
                                [base + i * 3600, 2e-6, 2.04e-6, 1.97e-6, 2e-6 + (i % 2) * 1e-8, 5000.0]
                                for i in range(12)
                            ]
                        }
                    }
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    mock_cg = CoinGeckoOnchainClient(
        api_key="CG-test-key",
        tier="pro",
        transport=httpx.MockTransport(mock_handler),
    )
    app.state.services.coingecko_client = mock_cg

    with TestClient(app) as client:
        # 1. Presets endpoint
        r_presets = client.get("/solana/execution-audit/presets")
        assert r_presets.status_code == 200
        presets_body = r_presets.json()
        assert presets_body["ok"] is True
        assert presets_body["attribution"] == ATTRIBUTION_TEXT
        assert len(presets_body["presets"]) == 4

        # 2. Deterministic thin-pool replay scenario
        r_trap = client.get(
            "/solana/execution-audit",
            params={"output_mint": BONK_MINT, "amount": "15", "scenario": "thin_pool_trap"},
        )
        assert r_trap.status_code == 200
        trap_body = r_trap.json()
        assert trap_body["verdict"] == "block"
        assert trap_body["risk_assessment"]["eligible_for_swap"] is False

        # 3. Live CoinGecko audit path (with Jupiter skipped cleanly)
        r_live = client.get(
            "/solana/execution-audit",
            params={"output_mint": BONK_MINT, "amount": "2", "include_jupiter": "false"},
        )
        assert r_live.status_code == 200
        live_body: Dict[str, Any] = r_live.json()
        assert live_body["ok"] is True
        assert live_body["mode"] == "live_coingecko"
        assert live_body["verdict"] == "pass"
        assert live_body["token"]["symbol"] == "BONK"
        assert live_body["metrics"]["order_size_usd"] == pytest.approx(320.0)
        assert len(live_body["ohlcv_24h"]) == 12

        # 4. Input validation checks
        r_bad_mint = client.get(
            "/solana/execution-audit",
            params={"output_mint": "not-a-valid-mint-at-all-123456789012"},
        )
        assert r_bad_mint.status_code == 400
        assert r_bad_mint.json()["code"] == "INVALID_MINT"

        r_same = client.get(
            "/solana/execution-audit",
            params={"input_mint": SOL_MINT, "output_mint": SOL_MINT, "amount": "1"},
        )
        assert r_same.status_code == 400
        assert r_same.json()["code"] == "IDENTICAL_MINTS"

        r_bad_amt = client.get(
            "/solana/execution-audit",
            params={"output_mint": BONK_MINT, "amount": "-5"},
        )
        assert r_bad_amt.status_code == 400
        assert r_bad_amt.json()["code"] == "INVALID_AMOUNT"


def test_optional_static_frontend_spa_serving(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>Noa SPA</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")
    secret_outside = tmp_path / "secret.txt"
    secret_outside.write_text("do-not-leak", encoding="utf-8")

    monkeypatch.setenv("APP_ENV", "demo")
    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    monkeypatch.setenv("SERVE_STATIC_FRONTEND_DIR", str(dist))
    app = create_app()

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert "Noa SPA" in client.get("/execution-guard").text
        assert client.get("/assets/app.js").status_code == 200
        # API routes remain higher priority than SPA fallback
        assert client.get("/solana/execution-audit/presets").status_code == 200
        assert client.get("/health/live").status_code == 200
        # Path traversal cannot escape static_root
        r_escape = client.get("/../secret.txt")
        assert r_escape.status_code == 404
        assert "do-not-leak" not in r_escape.text


def test_execution_audit_routes_and_spa_path_are_404_when_disabled(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>Noa SPA</body></html>", encoding="utf-8")

    monkeypatch.setenv("APP_ENV", "demo")
    monkeypatch.delenv("EXECUTION_AUDIT_ENABLED", raising=False)
    monkeypatch.setenv("SERVE_STATIC_FRONTEND_DIR", str(dist))
    app = create_app()

    with TestClient(app) as client:
        assert client.get("/solana/execution-audit/presets").status_code == 404
        assert client.get("/execution-guard").status_code == 404
