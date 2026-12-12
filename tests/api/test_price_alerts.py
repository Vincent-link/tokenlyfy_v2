import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.price_alerts as _noa_api_price_alerts
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.trading as _noa_trading
import importlib
import json

import base58
import pytest
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.trading.intent import IntentResult, safe_intent_semantics

CATE_MINT = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"


def _mock_alert_semantics(monkeypatch, app_module, *, threshold_usd):
    """Frozen Flash result; endpoint binds CATE to the authenticated wallet."""
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k: IntentResult(
        "general_qa", "simple", False, 1.0, "frozen Flash alert semantics", "llm",
        semantics={
            **safe_intent_semantics(),
            "request_mode": "action",
            "price_alert": {
                "symbol": "CATE", "mint": None, "direction": "below", "threshold_usd": threshold_usd,
            },
            "focus_symbols": ["CATE"],
        },
    ))
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail(
        "structured price-alert controls must not invoke the main model"
    ))


def _login(client: TestClient) -> tuple[str, str]:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    signature = base58.b58encode(
        signing_key.sign(nonce["message"].encode()).signature
    ).decode()
    result = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    ).json()
    client.headers.update({"Origin": "http://localhost:5173"})
    return result["user_id"], address


def test_price_alert_requires_two_hits_and_notifies_once(tmp_path):
    storage = TradingStorage(str(tmp_path / "alerts.db"), migrate_json=False)
    alert = storage.create_price_alert(
        alert_id="alert-1",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="below",
        threshold_usd=0.005,
        last_price_usd=0.006,
    )
    assert alert["status"] == "active"
    assert storage.process_price_sample("alert-1", 0.0049, required_hits=2) is None
    notification = storage.process_price_sample("alert-1", 0.0048, required_hits=2)
    assert notification is not None
    assert "跌破 $0.005" in notification["body"]
    assert storage.process_price_sample("alert-1", 0.0047, required_hits=2) is None
    assert len(storage.list_alert_notifications("user-1")) == 1
    assert storage.get_price_alert("user-1", "alert-1")["status"] == "triggered"


def test_price_alert_threshold_is_inclusive_and_expiry_is_persisted(tmp_path, monkeypatch):
    storage = TradingStorage(str(tmp_path / "inclusive-alerts.db"), migrate_json=False)
    storage.create_price_alert(
        alert_id="below-equal",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="below",
        threshold_usd=0.005,
    )
    notification = storage.process_price_sample("below-equal", 0.005, required_hits=1)
    assert notification is not None

    storage.create_price_alert(
        alert_id="above-equal",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="above",
        threshold_usd=0.01,
    )
    notification = storage.process_price_sample("above-equal", 0.01, required_hits=1)
    assert notification is not None

    storage.create_price_alert(
        alert_id="expired",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="above",
        threshold_usd=1,
        expires_at="2000-01-01T00:00:00+00:00",
    )
    storage.create_price_alert(
        alert_id="expired-while-paused",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="above",
        threshold_usd=1,
        expires_at="2999-01-01T00:00:00+00:00",
    )
    assert storage.set_price_alert_status(
        "user-1", "expired-while-paused", "paused"
    )["status"] == "paused"
    import hello_agents.infrastructure.repositories.alerts as storage_module

    monkeypatch.setattr(storage_module, "_utc_now_iso", lambda: "3000-01-01T00:00:00+00:00")
    assert storage.list_active_price_alerts() == []
    assert storage.get_price_alert("user-1", "expired")["status"] == "expired"
    rows = {row["id"]: row for row in storage.list_price_alerts("user-1")}
    assert rows["expired-while-paused"]["status"] == "expired"


def test_price_alert_status_transitions_and_mark_all_read(tmp_path):
    storage = TradingStorage(str(tmp_path / "alert-status.db"), migrate_json=False)
    storage.create_price_alert(
        alert_id="alert-1",
        user_id="user-1",
        mint=CATE_MINT,
        symbol="CATE",
        direction="below",
        threshold_usd=0.005,
    )
    assert storage.set_price_alert_status("user-1", "alert-1", "paused")["status"] == "paused"
    assert storage.set_price_alert_status("user-1", "alert-1", "active")["status"] == "active"
    assert storage.process_price_sample("alert-1", 0.004, required_hits=1) is not None
    assert storage.set_price_alert_status("user-1", "alert-1", "active") is None
    assert storage.mark_all_alert_notifications_read("user-1") == 1
    assert storage.list_alert_notifications("user-1", unread_only=True) == []


def test_alert_api_and_chat_confirmation_card_payload(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    _mock_alert_semantics(monkeypatch, app_module, threshold_usd="0.005")
    db_path = tmp_path / "alert-api.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_api_price_alerts,
        "fetch_jupiter_prices_usd",
        lambda _mints: {CATE_MINT: 0.009748},
    )

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id, address = _login(client)
    storage = TradingStorage(str(db_path), migrate_json=False)
    storage.update_profile(
        user_id,
        wallet_tokens_snapshot={f"solana:{address}": [{
            "kind": "token",
            "symbol": "CATE",
            "name": "Cate",
            "mint": CATE_MINT,
            "amount_human": "229",
        }]},
    )

    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "帮我监控 CATE 价格，跌破 0.005 提醒我", "user_id": user_id},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]
    done = events[-1]["response"]
    draft = done["price_alert_draft"]
    assert draft["mint"] == CATE_MINT
    assert draft["direction"] == "below"
    assert draft["threshold_usd"] == 0.005
    assert "不会自动交易" in done["reply"]
    assert storage.list_price_alerts(user_id) == []

    created = client.post("/alerts", json=draft)
    assert created.status_code == 200
    alert = created.json()["alert"]
    assert alert["status"] == "active"
    assert alert["last_price_usd"] == 0.009748

    listed = client.get("/alerts").json()["alerts"]
    assert listed[0]["id"] == alert["id"]
    cancelled = client.delete(f"/alerts/{alert['id']}").json()["alert"]
    assert cancelled["status"] == "cancelled"
    assert client.patch(f"/alerts/{alert['id']}", json={"status": "active"}).status_code == 404


def test_price_alert_chat_understands_reaching_a_price():
    from hello_agents.api.trading_chat_ui import resolve_chat_price_alert

    asset_refs = [{"symbol": "CATE", "mint": CATE_MINT}]
    falling = resolve_chat_price_alert("CATE 跌到 0.005 时提醒我", asset_refs=asset_refs)
    rising = resolve_chat_price_alert("CATE 涨到 0.02 时通知我", asset_refs=asset_refs)
    assert falling and falling["direction"] == "below"
    assert rising and rising["direction"] == "above"


def test_ambiguous_pullback_alert_returns_clickable_price_choices(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    _mock_alert_semantics(monkeypatch, app_module, threshold_usd=None)
    db_path = tmp_path / "alert-clarification.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_api_price_alerts,
        "fetch_jupiter_prices_usd",
        lambda _mints: {CATE_MINT: 0.01},
    )

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id, address = _login(client)
    storage = TradingStorage(str(db_path), migrate_json=False)
    storage.update_profile(
        user_id,
        wallet_tokens_snapshot={f"solana:{address}": [{
            "kind": "token",
            "symbol": "CATE",
            "name": "Cate",
            "mint": CATE_MINT,
            "amount_human": "229",
        }]},
    )

    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "帮我设个提醒，等 CATE 回调再看", "user_id": user_id},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]

    done = events[-1]["response"]
    assert done["price_alert_draft"] is None
    assert done["stream_mode"] == "non_stream"
    assert "没有设置价格提醒" not in done["reply"]
    assert "下一步你可以" in done["reply"]
    assert "不会自动交易" in done["reply"]
    assert storage.list_price_alerts(user_id) == []
    assert [action["message"] for action in done["quick_actions"]] == [
        "CATE 跌破 $0.0095 提醒我",
        "CATE 跌破 $0.009 提醒我",
        "CATE 跌破 $0.008 提醒我",
    ]


def test_open_price_alerts_not_truncated_by_100_historical_alerts(tmp_path):
    storage = TradingStorage(str(tmp_path / "alerts-limit.db"), migrate_json=False)
    for idx in range(50):
        storage.create_price_alert(
            alert_id=f"open-{idx}",
            user_id="user-1",
            mint=CATE_MINT,
            symbol="CATE",
            direction="below",
            threshold_usd=0.001 + idx * 0.0001,
        )
    for idx in range(110):
        storage.create_price_alert(
            alert_id=f"closed-{idx}",
            user_id="user-1",
            mint=CATE_MINT,
            symbol="CATE",
            direction="above",
            threshold_usd=10.0 + idx,
        )
        storage.set_price_alert_status("user-1", f"closed-{idx}", "cancelled")

    open_alerts = storage.list_open_price_alerts("user-1")
    assert len(open_alerts) == 50
