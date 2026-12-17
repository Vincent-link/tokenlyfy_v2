from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.recommended_prompts as _noa_api_recommended_prompts
import hello_agents.api.services.wallet as _noa_api_services_wallet

from datetime import datetime, timedelta, timezone
import importlib
import json
import re
import sqlite3

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage


ORIGIN = "http://localhost:5173"


def _create_app(monkeypatch, tmp_path):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "recommended-endpoint.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "0")
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0")
    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_LLM_ENABLED", "0")
    monkeypatch.setenv("LLM_API_KEY", "your-api-key-here")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    return app_module, app_module.create_app(), db_path


def _login(client: TestClient) -> str:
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
    return linked.json()["user_id"]


def _get_prompts(client: TestClient, user_id: str):
    return client.get(
        "/prompts/recommended",
        params={"user_id": user_id},
        headers={"x-user-id": user_id},
    )


def test_authenticated_endpoint_recovers_when_generator_returns_empty(
    monkeypatch,
    tmp_path,
):
    app_module, app, _db_path = _create_app(monkeypatch, tmp_path)
    monkeypatch.setattr(
        _noa_api_recommended_prompts,
        "generate_personalized_recommendations",
        lambda **_kwargs: {
            "prompts": [],
            "source": "rules",
            "candidate_count": 0,
            "cooldown_relaxed": True,
        },
    )
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)

    response = _get_prompts(client, user_id)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert payload["cache_hit"] is False
    assert len(payload["prompts"]) == 10
    assert all(row.get("id") and row.get("text") for row in payload["prompts"])


def test_authenticated_endpoint_ignores_empty_cached_prompt_list(
    monkeypatch,
    tmp_path,
):
    _app_module, app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)
    first = _get_prompts(client, user_id)
    assert first.status_code == 200, first.text
    assert len(first.json()["prompts"]) == 10

    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE prompt_recommendation_cache SET prompts_json = '[]', expires_at = ? "
            "WHERE user_id = ?",
            (expires_at, user_id),
        )
        conn.commit()

    second = _get_prompts(client, user_id)

    assert second.status_code == 200, second.text
    assert second.json()["cache_hit"] is False
    assert len(second.json()["prompts"]) == 10


def _add_holdings(db_path, user_id, symbol="JUP"):
    storage = TradingStorage(str(db_path), migrate_json=False)
    storage.update_profile(user_id, wallet_tokens_snapshot={"solana:test": [
        {"kind": "native", "symbol": "SOL", "amount_human": "0.02", "usd_estimate": "2.4"},
        {"kind": "token", "symbol": symbol, "amount_human": "31", "usd_estimate": "11"},
    ]})
    return storage


def test_cached_pool_rotates_and_records_every_impression(monkeypatch, tmp_path):
    module, app, db_path = _create_app(monkeypatch, tmp_path)
    generate = _noa_api_recommended_prompts.generate_personalized_recommendations
    calls = []

    def record(**kwargs):
        calls.append(kwargs)
        return generate(**kwargs)

    monkeypatch.setattr(_noa_api_recommended_prompts, "generate_personalized_recommendations", record)
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)
    _add_holdings(db_path, user_id)
    batches = [_get_prompts(client, user_id).json() for _ in range(4)]
    assert len(calls) == 1
    assert not batches[0]["cache_hit"]
    assert all(batch["cache_hit"] for batch in batches[1:])
    ids = [row["id"] for batch in batches for row in batch["prompts"]]
    assert len(set(ids)) == len(ids) == 40
    assert batches[0]["candidate_count"] >= 30
    assert any("JUP" in row["text"] for row in batches[0]["prompts"])
    with sqlite3.connect(db_path) as conn:
        count = conn.execute("SELECT sum(show_count) FROM prompt_impressions WHERE user_id = ?", (user_id,)).fetchone()[0]
    assert count == 40
    assert _get_prompts(client, user_id).headers["Cache-Control"] == "no-store"


def test_generation_failure_fallback_still_uses_holdings(monkeypatch, tmp_path):
    module, app, db_path = _create_app(monkeypatch, tmp_path)

    def fail(**kwargs):
        raise TimeoutError("model unavailable")

    monkeypatch.setattr(_noa_api_recommended_prompts, "generate_personalized_recommendations", fail)
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)
    _add_holdings(db_path, user_id)
    payload = _get_prompts(client, user_id).json()
    assert payload["source"] == "rules"
    assert len(payload["prompts"]) == 10
    assert any("JUP" in row["text"] for row in payload["prompts"])
    second = _get_prompts(client, user_id).json()
    assert second["cache_hit"]
    assert not {row["id"] for row in payload["prompts"]} & {row["id"] for row in second["prompts"]}


def test_changed_wallet_snapshot_invalidates_pool_and_cross_user_access_is_denied(monkeypatch, tmp_path):
    _module, app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)
    _add_holdings(db_path, user_id)
    first = _get_prompts(client, user_id).json()
    assert any("JUP" in row["text"] for row in first["prompts"])
    _add_holdings(db_path, user_id, symbol="MET")
    second = _get_prompts(client, user_id).json()
    assert not second["cache_hit"]
    assert any("MET" in row["text"] for row in second["prompts"])
    assert not any("JUP" in row["text"] for row in second["prompts"])
    other = TestClient(app, base_url=ORIGIN)
    assert _get_prompts(other, user_id).status_code == 401
    _login(other)
    assert _get_prompts(other, user_id).status_code == 403


def test_guest_pool_does_not_claim_wallet_holdings(monkeypatch, tmp_path):
    _module, app, _path = _create_app(monkeypatch, tmp_path)
    payload = TestClient(app, base_url=ORIGIN).get("/prompts/recommended").json()
    assert len(payload["prompts"]) == 10
    assert all(not row["balance_relevant"] for row in payload["prompts"])
    assert len({row["category"] for row in payload["prompts"]}) >= 5


def test_copy_version_refreshes_an_unexpired_legacy_pool(monkeypatch, tmp_path):
    from hello_agents.api import recommended_prompts as prompt_module

    _module, app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=ORIGIN)
    user_id = _login(client)
    with monkeypatch.context() as legacy:
        legacy.setattr(prompt_module, "RECOMMENDATION_COPY_VERSION", 3)
        assert _get_prompts(client, user_id).status_code == 200
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT prompts_json FROM prompt_recommendation_cache WHERE user_id = ?", (user_id,),
        ).fetchone()
        old_pool = json.loads(row[0])
        for prompt in old_pool:
            prompt["text"] = f"旧版冗长推荐：{prompt['text']}"
        conn.execute(
            "UPDATE prompt_recommendation_cache SET prompts_json = ? WHERE user_id = ?",
            (json.dumps(old_pool, ensure_ascii=False), user_id),
        )
        conn.commit()

    refreshed = _get_prompts(client, user_id)
    assert refreshed.status_code == 200, refreshed.text
    payload = refreshed.json()
    assert payload["cache_hit"] is False
    assert len(payload["prompts"]) == 10
    assert all("旧版冗长推荐" not in row["text"] for row in payload["prompts"])


def test_locale_parameter_returns_localized_prompts_and_isolates_cache(monkeypatch, tmp_path):
    _module, app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=ORIGIN)
    has_cjk = re.compile(r"[\u4e00-\u9fff]")

    guest_zh = client.get("/prompts/recommended", params={"locale": "zh"})
    assert guest_zh.status_code == 200, guest_zh.text
    guest_zh_payload = guest_zh.json()
    assert any(has_cjk.search(row["text"]) for row in guest_zh_payload["prompts"])

    guest_en = client.get("/prompts/recommended", params={"locale": "en"})
    assert guest_en.status_code == 200, guest_en.text
    guest_en_payload = guest_en.json()
    assert guest_en_payload["cache_hit"] is False
    assert len(guest_en_payload["prompts"]) == 10
    assert all(not has_cjk.search(row["text"]) for row in guest_en_payload["prompts"])

    user_id = _login(client)
    zh_first = client.get(
        "/prompts/recommended",
        params={"user_id": user_id, "locale": "zh"},
        headers={"x-user-id": user_id},
    )
    assert zh_first.status_code == 200, zh_first.text
    zh_first_payload = zh_first.json()
    assert zh_first_payload["cache_hit"] is False
    assert any(has_cjk.search(row["text"]) for row in zh_first_payload["prompts"])

    zh_cached = client.get(
        "/prompts/recommended",
        params={"user_id": user_id, "locale": "zh"},
        headers={"x-user-id": user_id},
    )
    assert zh_cached.status_code == 200, zh_cached.text
    zh_cached_payload = zh_cached.json()
    assert zh_cached_payload["cache_hit"] is True
    assert any(has_cjk.search(row["text"]) for row in zh_cached_payload["prompts"])

    en_first = client.get(
        "/prompts/recommended",
        params={"user_id": user_id, "locale": "en"},
        headers={"x-user-id": user_id},
    )
    assert en_first.status_code == 200, en_first.text
    en_first_payload = en_first.json()
    assert en_first_payload["cache_hit"] is False
    assert len(en_first_payload["prompts"]) == 10
    assert all(not has_cjk.search(row["text"]) for row in en_first_payload["prompts"])

    en_cached = client.get(
        "/prompts/recommended",
        params={"user_id": user_id, "locale": "en"},
        headers={"x-user-id": user_id},
    )
    assert en_cached.status_code == 200, en_cached.text
    en_cached_payload = en_cached.json()
    assert en_cached_payload["cache_hit"] is True
    assert all(not has_cjk.search(row["text"]) for row in en_cached_payload["prompts"])
