"""Targeted regression tests for Wave 3 deploy, contract, multi-worker, and preflight fixes."""

from __future__ import annotations

import asyncio
from datetime import date
import importlib
import os
from pathlib import Path
from types import SimpleNamespace

import base58
import httpx
from fastapi.testclient import TestClient
from nacl.signing import SigningKey
import pytest

from hello_agents.api import chat_runtime as chat_runtime_module
from hello_agents.api.services import concepts as concepts_service
from hello_agents.coingecko.client import CoinGeckoOnchainClient
from hello_agents.trading.fact_registry import load_fact_registry
from scripts.preflight_production import validate


REPO_ROOT = Path(__file__).resolve().parents[2]


def _base_preflight_config() -> dict[str, str]:
    return {
        "APP_ENV": "production",
        "APP_ORIGIN": "https://noa.example.org",
        "TRUSTED_HOSTS": "noa.example.org,localhost,127.0.0.1",
        "WALLET_AUTH_ALLOWED_ORIGINS": "https://noa.example.org",
        "TRADING_CORS_ORIGINS": "https://noa.example.org",
        "TRUSTED_PROXY_CIDRS": "172.16.0.0/12",
        "WALLET_AUTH_COOKIE_SECURE": "1",
        "WALLET_AUTH_EXPOSE_BEARER_TOKEN": "0",
        "TRADING_DEV_AUTH_BYPASS_SIGNATURE": "0",
        "RATE_LIMIT_REDIS_URL": "redis://redis:6379/0",
        "LLM_BASE_URL": "https://llm.example.org/v1",
        "LLM_API_KEY": "secret-value-with-enough-entropy",
        "SOLANA_RPC_URL": "https://tenant.rpc-provider.example/rpc",
        "SOLANA_MAX_ORDER_USD": "20",
        "SOLANA_MAX_PRICE_IMPACT_PCT": "1",
        "SOLANA_TRADING_ENABLED": "0",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
    }


def test_preflight_rejects_referral_fee_config_and_warns_on_overdue_facts(monkeypatch) -> None:
    cfg_acc = {**_base_preflight_config(), "TOKENLYFY_REFERRAL_ACCOUNT": "SomeReferralPubkey1111111111111111111111"}
    errors_acc, _ = validate(cfg_acc, "controlled-beta")
    assert any("referral_fee" in err for err in errors_acc)

    cfg_bps = {**_base_preflight_config(), "TOKENLYFY_REFERRAL_FEE_BPS": "50"}
    errors_bps, _ = validate(cfg_bps, "controlled-beta")
    assert any("referral_fee" in err for err in errors_bps)

    real_registry = load_fact_registry()

    class _StaleRegistry:
        facts = real_registry.facts

        def validate_reference(self, fact_id: str, **_kwargs):
            return real_registry.validate_reference(fact_id, as_of=date(2099, 1, 1))

    monkeypatch.setattr(
        "hello_agents.trading.fact_registry.load_fact_registry",
        lambda *_a, **_kw: _StaleRegistry(),
    )
    errors, warnings = validate(_base_preflight_config(), "controlled-beta")
    assert errors == []
    assert any("复核" in warning for warning in warnings)


def test_concept_reply_retains_overdue_facts_with_caveat(monkeypatch) -> None:
    real_registry = load_fact_registry()

    class _StaleRegistry:
        content_version = real_registry.content_version
        generated_at = real_registry.generated_at

        def find(self, query: str, *, limit: int = 4):
            return real_registry.find(query, limit=limit)

        def validate_reference(self, fact_id: str, **_kwargs):
            return real_registry.validate_reference(fact_id, as_of=date(2099, 1, 1))

        def get(self, fact_id: str):
            return real_registry.get(fact_id)

    monkeypatch.setattr(
        "hello_agents.trading.fact_registry.load_fact_registry",
        lambda *_a, **_kw: _StaleRegistry(),
    )
    reply, refs = concepts_service._build_verified_concept_reply(
        "Solana 的 processed、confirmed、finalized 有什么区别？"
    )
    assert "solana.confirmation.levels" in refs
    assert "待复核：原定复核截止日" in reply


def test_concurrent_health_ready_coalesces_llm_probe_and_metrics_emits_worker_pid(
    tmp_path: Path, monkeypatch
) -> None:
    import hello_agents.api.configuration as cfg
    import hello_agents.api.services.wallet as wallet_svc

    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "ready-lock.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("LLM_HEALTH_UNHEALTHY_REPROBE_SECONDS", "1")
    monkeypatch.setenv("LLM_HEALTH_REPROBE_SECONDS", "1")
    monkeypatch.setattr(wallet_svc, "_sync_wallet_profile", lambda *_a, **_kw: None)

    probe_calls = 0

    def slow_probe() -> str | None:
        nonlocal probe_calls
        probe_calls += 1
        return None

    monkeypatch.setattr(cfg, "_probe_llm_api_key", slow_probe)
    app_module = importlib.import_module("hello_agents.api.app")
    app = app_module.create_app()

    # Force expiry of checked_at by waiting just over 1s
    async def exercise():
        await asyncio.sleep(1.05)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as ac:
            r1, r2 = await asyncio.gather(
                ac.get("/health/ready"),
                ac.get("/health/ready"),
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert probe_calls - initial_calls == 0

            d1, d2 = await asyncio.gather(
                ac.get("/health/dependencies"),
                ac.get("/health/dependencies"),
            )
            assert d1.status_code == 200
            assert d2.status_code == 200
            metrics = await ac.get("/metrics")
            assert metrics.status_code == 200
            assert f'noa_worker_info{{pid="{os.getpid()}"}} 1' in metrics.text

    initial_calls = probe_calls
    asyncio.run(exercise())
    assert probe_calls - initial_calls == 1


def test_turn_lock_unavailable_returns_503_instead_of_409(tmp_path: Path, monkeypatch) -> None:
    import hello_agents.api.configuration as cfg
    import hello_agents.api.services.wallet as wallet_svc

    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "turn-lock.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(cfg, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_svc, "_sync_wallet_profile", lambda *_a, **_kw: None)

    app_module = importlib.import_module("hello_agents.api.app")

    class _BrokenTurns:
        def acquire(self, _session_id: str):
            raise chat_runtime_module.TurnLockUnavailableError("redis down")

        def release(self, _session_id: str, _token: str) -> None:
            return None

    monkeypatch.setattr(
        app_module.chat_runtime_module,
        "create_session_turn_registry",
        lambda *_a, **_kw: _BrokenTurns(),
    )
    app = app_module.create_app()

    sk = SigningKey.generate()
    address = base58.b58encode(bytes(sk.verify_key)).decode()
    with TestClient(app, base_url="http://localhost:5173") as client:
        nonce = client.post(
            "/wallet/auth/nonce",
            json={"address": address, "origin": "http://localhost:5173"},
            headers={"Origin": "http://localhost:5173"},
        ).json()
        sig = base58.b58encode(sk.sign(nonce["message"].encode()).signature).decode()
        client.post(
            "/wallet/link",
            json={
                "connections": [{"chain_id": "solana", "address": address}],
                "message": nonce["message"],
                "signature": sig,
                "challenge_id": nonce["challenge_id"],
            },
            headers={"Origin": "http://localhost:5173"},
        )
        res = client.post(
            "/trading/chat",
            json={"message": "hello"},
            headers={"Origin": "http://localhost:5173"},
        )
        assert res.status_code == 503
        assert res.json()["code"] == "TURN_LOCK_UNAVAILABLE"


def test_deploy_assets_include_rust_verifier_and_privy_csp() -> None:
    api_dockerfile = (REPO_ROOT / "deploy" / "api.Dockerfile").read_text(encoding="utf-8")
    assert "AS rust-verifier" in api_dockerfile
    assert "rust/noa_tx_verifier/Cargo.toml" in api_dockerfile
    assert "maturin build" in api_dockerfile

    nginx_https = (REPO_ROOT / "deploy" / "nginx.https.conf.template").read_text(encoding="utf-8")
    assert "https://auth.privy.io" in nginx_https
    assert "client_max_body_size 128k;" in nginx_https
    assert "Cache-Control \"no-cache, no-store, must-revalidate\"" in nginx_https

    compose_pg = (REPO_ROOT / "compose.postgres.yaml").read_text(encoding="utf-8")
    assert compose_pg.count('SKIP_RUNTIME_SCHEMA_INIT: "1"') == 2


def test_execution_audit_uses_solana_trading_client_order(monkeypatch) -> None:
    import hello_agents.api.configuration as cfg
    import hello_agents.api.services.wallet as wallet_svc

    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    monkeypatch.setattr(cfg, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_svc, "_sync_wallet_profile", lambda *_a, **_kw: None)

    app_module = importlib.import_module("hello_agents.api.app")
    app = app_module.create_app()

    sol = "So11111111111111111111111111111111111111112"
    bonk = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

    def mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(f"/tokens/{sol}"):
            return httpx.Response(200, json={"data": {"attributes": {"address": sol, "symbol": "SOL", "name": "Solana", "decimals": 9, "price_usd": "160.0"}}})
        if path.endswith(f"/tokens/{bonk}"):
            return httpx.Response(200, json={"data": {"attributes": {"address": bonk, "symbol": "BONK", "name": "Bonk", "decimals": 5, "price_usd": "0.00002", "volume_usd": {"h24": "500000"}}}})
        if path.endswith(f"/tokens/{bonk}/pools"):
            return httpx.Response(200, json={"data": [{"attributes": {"address": "pool1", "name": "BONK / SOL", "reserve_in_usd": "400000", "pool_created_at": "2026-01-01T00:00:00Z", "volume_usd": {"h1": "1000", "h24": "100000"}, "price_change_percentage": {"h1": "0", "h24": "0"}, "transactions": {"h1": {"buys": 10, "sells": 10}, "h24": {"buys": 100, "sells": 90, "unique_traders": 80}}, "base_token_price_usd": "0.00002"}, "relationships": {"dex": {"data": {"id": "orca"}}}}]})
        if path.endswith(f"/tokens/{bonk}/info"):
            return httpx.Response(200, json={"data": {"attributes": {"gt_score": 80, "holders": {"count": 10000, "distribution_percentage": {"top_10": "20"}}, "mint_authority": "no", "freeze_authority": "no", "is_honeypot": False}}})
        if "/ohlcv/hour" in path:
            return httpx.Response(200, json={"data": {"attributes": {"ohlcv_list": [[1797000000 + i * 3600, 2e-5, 2.02e-5, 1.98e-5, 2e-5, 5000.0] for i in range(6)]}}})
        return httpx.Response(404, json={})

    app.state.services.coingecko_client = CoinGeckoOnchainClient(
        api_key="CG-test-key",
        tier="pro",
        transport=httpx.MockTransport(mock_handler),
    )

    order_calls: list[dict] = []

    class _FakeJupiterClient:
        async def order(self, **kwargs):
            order_calls.append(kwargs)
            return {
                "outAmount": "1600000000000",
                "priceImpactPct": "0.1",
                "router": "Metis",
                "routePlan": [{"swapInfo": {"label": "Orca"}}],
            }

    app.state.services.solana_trading = SimpleNamespace(
        trading_enabled=False,
        client=_FakeJupiterClient(),
    )

    with TestClient(app) as client:
        res = client.get(
            "/solana/execution-audit",
            params={"output_mint": bonk, "amount": "2", "include_jupiter": "true"},
        )
        assert res.status_code == 200
        assert len(order_calls) == 1
        assert res.json()["jupiter_quote_summary"]["checked_with_jupiter"] is True
