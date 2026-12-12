from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.recommended_prompts as _noa_api_recommended_prompts
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.wallet as _noa_wallet

import importlib
import sqlite3

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.chat_runtime import load_expensive_endpoint_rate_limit_config
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.wallet.balance_types import AggregatedBalance


ORIGIN = "http://localhost:5173"


def _configure_runtime(monkeypatch, tmp_path) -> tuple[object, str]:
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = str(tmp_path / "expensive-rate-limits.db")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", db_path)
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "0")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_LLM_ENABLED", "0")
    monkeypatch.setenv("EXPENSIVE_ENDPOINT_RATE_WINDOW_SECONDS", "37")
    monkeypatch.setenv("WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_USER", "1")
    monkeypatch.setenv("WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_IP", "20")
    monkeypatch.setenv("WALLET_ACTIVITIES_SYNC_RATE_LIMIT_USER", "1")
    monkeypatch.setenv("WALLET_ACTIVITIES_SYNC_RATE_LIMIT_IP", "20")
    monkeypatch.setenv("WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_USER", "1")
    monkeypatch.setenv("WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_IP", "20")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_USER", "1")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_IP", "20")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    return app_module, db_path


def _login(client: TestClient) -> tuple[str, str]:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    challenge = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": ORIGIN},
        headers={"Origin": ORIGIN},
    ).json()
    signature = base58.b58encode(
        signing_key.sign(challenge["message"].encode()).signature
    ).decode()
    linked = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": challenge["message"],
            "signature": signature,
            "challenge_id": challenge["challenge_id"],
        },
        headers={"Origin": ORIGIN},
    )
    assert linked.status_code == 200, linked.text
    client.headers.update({"Origin": ORIGIN})
    return linked.json()["user_id"], address


def test_expensive_limit_configuration_has_safe_bounds(monkeypatch):
    monkeypatch.setenv("EXPENSIVE_ENDPOINT_RATE_WINDOW_SECONDS", "0")
    monkeypatch.setenv("WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_USER", "999999")
    monkeypatch.setenv("WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_USER", "0")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_IP", "invalid")

    config = load_expensive_endpoint_rate_limit_config()

    assert config.window_seconds == 10
    assert config.portfolio_refresh_user == 120
    assert config.activities_backfill_user == 1
    assert config.recommended_generation_ip == 20


def test_rpc_and_generation_limits_skip_cache_only_reads(monkeypatch, tmp_path):
    app_module, db_path = _configure_runtime(monkeypatch, tmp_path)

    class OfflineRegistry:
        def fetch_all_chains(self, connections):
            return AggregatedBalance(connections=connections, errors=["rpc unavailable"])

    monkeypatch.setattr(_noa_wallet, "create_default_registry", lambda: OfflineRegistry())
    monkeypatch.setattr(
        _noa_api_recommended_prompts,
        "generate_personalized_recommendations",
        lambda **_kwargs: {
            "prompts": _noa_api_recommended_prompts.get_recommended_prompts()[:4],
            "source": "rules",
        },
    )
    monkeypatch.setattr(
        _noa_api_services_wallet,
        "_solana_rpc",
        lambda method, _params: [] if method == "getSignaturesForAddress" else None,
    )
    client = TestClient(app_module.create_app(), base_url=ORIGIN)
    user_id, address = _login(client)

    # A live portfolio refresh consumes its budget; cache-only reads remain usable.
    assert client.get("/wallet/portfolio", params={"refresh": 1}).status_code == 200
    limited = client.get("/wallet/portfolio", params={"refresh": 1})
    assert limited.status_code == 429
    assert limited.json()["code"] == "WALLET_PORTFOLIO_REFRESH_RATE_LIMITED"
    assert limited.headers["Retry-After"] == "37"
    assert client.get("/wallet/portfolio", params={"refresh": 0}).status_code == 200

    storage = TradingStorage(db_path, migrate_json=False)
    storage.upsert_wallet_activities(
        user_id=user_id,
        wallet_address=address,
        activities=[
            {
                "id": "cached-activity",
                "signature": "cached-activity",
                "block_time": 1_700_000_000,
                "status": "Success",
                "type": "Transaction",
                "asset_deltas": [],
            }
        ],
    )

    # offset pagination reads the durable ledger only and never consumes a sync budget.
    for _ in range(3):
        cached = client.get(
            "/wallet/activities",
            params={"offset": 1, "backfill": 0, "limit": 20},
        )
        assert cached.status_code == 200
        assert cached.json()["from_cache"] is True

    assert client.get(
        "/wallet/activities", params={"backfill": 0, "limit": 20}
    ).status_code == 200
    limited = client.get(
        "/wallet/activities", params={"backfill": 0, "limit": 20}
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "WALLET_ACTIVITIES_SYNC_RATE_LIMITED"

    assert client.get(
        "/wallet/activities", params={"backfill": 1, "limit": 20}
    ).status_code == 200
    limited = client.get(
        "/wallet/activities", params={"backfill": 1, "limit": 20}
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "WALLET_ACTIVITIES_BACKFILL_RATE_LIMITED"
    assert limited.headers["Retry-After"] == "37"

    # A valid recommendation cache hit is free; only a true regeneration is limited.
    first = client.get("/prompts/recommended", params={"user_id": user_id})
    assert first.status_code == 200
    cached = client.get("/prompts/recommended", params={"user_id": user_id})
    assert cached.status_code == 200
    assert cached.json()["cache_hit"] is True
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM prompt_recommendation_cache WHERE user_id = ?", (user_id,))
        conn.commit()
    limited = client.get("/prompts/recommended", params={"user_id": user_id})
    assert limited.status_code == 429
    assert limited.json()["code"] == "RECOMMENDED_PROMPTS_GENERATION_RATE_LIMITED"
    assert limited.headers["Retry-After"] == "37"


def test_expensive_endpoint_limiter_failure_is_closed(monkeypatch, tmp_path):
    app_module, _db_path = _configure_runtime(monkeypatch, tmp_path)
    rate_limit_module = importlib.import_module("hello_agents.api.rate_limit")

    class BrokenExpensiveLimiter:
        def allow(self, key, *, limit, window_seconds):
            del limit, window_seconds
            if key.startswith("expensive:"):
                raise ConnectionError("shared limiter unavailable")
            return True

    monkeypatch.setattr(
        rate_limit_module,
        "create_rate_limiter",
        lambda: BrokenExpensiveLimiter(),
    )
    client = TestClient(app_module.create_app(), base_url=ORIGIN)
    _user_id, _address = _login(client)

    response = client.get("/wallet/portfolio", params={"refresh": 1})

    assert response.status_code == 429
    assert response.json() == {
        "ok": False,
        "code": "WALLET_PORTFOLIO_REFRESH_RATE_LIMITED",
        "error": "请求过于频繁，请稍后重试",
    }
    assert response.headers["Retry-After"] == "37"


def test_expensive_endpoint_uses_authenticated_user_and_resolved_ip_buckets(
    monkeypatch,
    tmp_path,
):
    app_module, _db_path = _configure_runtime(monkeypatch, tmp_path)
    rate_limit_module = importlib.import_module("hello_agents.api.rate_limit")
    seen: list[str] = []

    class RecordingLimiter:
        def allow(self, key, *, limit, window_seconds):
            del limit, window_seconds
            seen.append(key)
            return True

    class OfflineRegistry:
        def fetch_all_chains(self, connections):
            return AggregatedBalance(connections=connections, errors=["rpc unavailable"])

    monkeypatch.setattr(rate_limit_module, "create_rate_limiter", lambda: RecordingLimiter())
    monkeypatch.setattr(_noa_wallet, "create_default_registry", lambda: OfflineRegistry())
    client = TestClient(app_module.create_app(), base_url=ORIGIN)
    user_id, _address = _login(client)

    response = client.get(
        "/wallet/portfolio",
        params={"refresh": 1},
        headers={"x-real-ip": "203.0.113.99"},
    )

    assert response.status_code == 200
    expensive_keys = {key for key in seen if key.startswith("expensive:")}
    assert expensive_keys == {
        f"expensive:wallet-portfolio-refresh:user:{user_id}",
        "expensive:wallet-portfolio-refresh:ip:testclient",
    }
