from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet

import base64
import importlib
import threading
from concurrent.futures import ThreadPoolExecutor

import base58
import pytest
import requests
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from nacl.signing import SigningKey

from hello_agents.api.price_alerts import (
    PushSubscriptionProblem,
    WebPushService,
    price_alert_monitor_enabled,
    validate_push_endpoint,
    validate_push_subscription,
)
from hello_agents.api.trading_storage import (
    PushSubscriptionLimitExceeded,
    PushSubscriptionOwnershipConflict,
    TradingStorage,
)
from hello_agents.api.worker import build_price_alert_monitor


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


_VAPID_PRIVATE = ec.derive_private_key(1, ec.SECP256R1())
VAPID_PRIVATE = _b64url((1).to_bytes(32, "big"))
P256DH = _b64url(
    _VAPID_PRIVATE.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
)
AUTH = _b64url(b"\x02" * 16)


def _login(client: TestClient) -> str:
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
    response = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200
    client.headers.update({"Origin": "http://localhost:5173"})
    return response.json()["user_id"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/fcm/send/id",
        "https://127.0.0.1/push",
        "https://localhost/push",
        "https://fcm.googleapis.com.evil.example/push",
        "https://user:password@fcm.googleapis.com/push",
        "https://fcm.googleapis.com:8443/push",
        "https://fcm.googleapis.com/push#fragment",
        "https://fcm.googleapis.com./push",
        "https://fcm.googleapis.com/push\n",
    ],
)
def test_push_endpoint_rejects_ssrf_and_ambiguous_urls(endpoint):
    with pytest.raises(PushSubscriptionProblem):
        validate_push_endpoint(endpoint)


def test_push_endpoint_accepts_only_default_or_explicit_hosts(monkeypatch):
    assert validate_push_endpoint("https://fcm.googleapis.com/fcm/send/id")
    assert validate_push_endpoint("https://updates.push.services.mozilla.com/wpush/v2/id")
    assert validate_push_endpoint("https://wns2-db5p.notify.windows.com/w/?token=id")

    monkeypatch.setenv("WEB_PUSH_ALLOWED_HOSTS", "push.example.com,.trusted.example")
    assert validate_push_endpoint("https://push.example.com/notify")
    assert validate_push_endpoint("https://eu.trusted.example/notify")
    with pytest.raises(PushSubscriptionProblem) as exc_info:
        validate_push_endpoint("https://trusted.example/notify")
    assert exc_info.value.code == "PUSH_ENDPOINT_NOT_ALLOWED"


def test_push_subscription_requires_bounded_valid_webpush_keys():
    validate_push_subscription("https://fcm.googleapis.com/fcm/send/id", P256DH, AUTH)

    with pytest.raises(PushSubscriptionProblem) as bad_public:
        validate_push_subscription("https://fcm.googleapis.com/fcm/send/id", "short", AUTH)
    assert bad_public.value.code == "INVALID_PUSH_KEYS"
    with pytest.raises(PushSubscriptionProblem) as bad_auth:
        validate_push_subscription("https://fcm.googleapis.com/fcm/send/id", P256DH, "short")
    assert bad_auth.value.code == "INVALID_PUSH_KEYS"


def test_production_never_loads_or_generates_vapid_private_key_in_sqlite(
    tmp_path, monkeypatch
):
    storage = TradingStorage(str(tmp_path / "push.db"), migrate_json=False)
    storage.set_app_meta("web_push_vapid_private_key", "legacy-private")
    storage.set_app_meta("web_push_vapid_public_key", P256DH)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.delenv("WEB_PUSH_VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("WEB_PUSH_VAPID_PUBLIC_KEY", raising=False)

    service = WebPushService(storage)

    assert service.available is False
    assert service.private_key == ""
    assert storage.get_app_meta("web_push_vapid_private_key") == "legacy-private"


def test_enabled_monitor_requires_explicit_vapid_keys(tmp_path, monkeypatch):
    storage = TradingStorage(str(tmp_path / "monitor.db"), migrate_json=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "1")
    monkeypatch.delenv("WEB_PUSH_VAPID_PRIVATE_KEY", raising=False)
    monkeypatch.delenv("WEB_PUSH_VAPID_PUBLIC_KEY", raising=False)

    assert price_alert_monitor_enabled() is True
    with pytest.raises(RuntimeError, match="requires explicit"):
        build_price_alert_monitor(storage)

    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", P256DH)
    assert build_price_alert_monitor(storage) is not None


def test_disabled_monitor_does_not_construct_push_service(tmp_path, monkeypatch):
    storage = TradingStorage(str(tmp_path / "disabled.db"), migrate_json=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("PRICE_ALERT_MONITOR_ENABLED", raising=False)

    assert price_alert_monitor_enabled() is False
    assert build_price_alert_monitor(storage) is None


def test_delivery_revalidates_legacy_rows_disables_redirects_and_has_timeout(
    tmp_path, monkeypatch
):
    import pywebpush

    storage = TradingStorage(str(tmp_path / "delivery.db"), migrate_json=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", P256DH)
    monkeypatch.setenv("WEB_PUSH_TIMEOUT_SECONDS", "999")
    storage.upsert_push_subscription(
        user_id="user-1",
        endpoint="https://fcm.googleapis.com/fcm/send/valid",
        p256dh=P256DH,
        auth=AUTH,
    )
    storage.upsert_push_subscription(
        user_id="user-1",
        endpoint="https://127.0.0.1/internal",
        p256dh=P256DH,
        auth=AUTH,
    )
    calls = []
    monkeypatch.setattr(pywebpush, "webpush", lambda **kwargs: calls.append(kwargs))

    WebPushService(storage).deliver(
        {"user_id": "user-1", "title": "title", "body": "body", "payload": {}}
    )

    assert len(calls) == 1
    assert calls[0]["timeout"] == 30.0
    session = calls[0]["requests_session"]
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda _self, _method, _url, **kwargs: kwargs,
    )
    assert session.request("POST", "https://example.com", allow_redirects=True)[
        "allow_redirects"
    ] is False
    assert [row["endpoint"] for row in storage.list_push_subscriptions("user-1")] == [
        "https://fcm.googleapis.com/fcm/send/valid"
    ]


def test_push_storage_enforces_per_user_quota_and_endpoint_ownership(tmp_path):
    storage = TradingStorage(str(tmp_path / "subscriptions.db"), migrate_json=False)
    first = "https://fcm.googleapis.com/fcm/send/one"
    second = "https://fcm.googleapis.com/fcm/send/two"
    third = "https://fcm.googleapis.com/fcm/send/three"

    assert storage.upsert_push_subscription(
        user_id="user-1", endpoint=first, p256dh=P256DH, auth=AUTH, max_per_user=2
    ) is True
    assert storage.upsert_push_subscription(
        user_id="user-1", endpoint=first, p256dh=P256DH, auth=AUTH, max_per_user=2
    ) is False
    assert storage.upsert_push_subscription(
        user_id="user-1", endpoint=second, p256dh=P256DH, auth=AUTH, max_per_user=2
    ) is True
    with pytest.raises(PushSubscriptionLimitExceeded):
        storage.upsert_push_subscription(
            user_id="user-1", endpoint=third, p256dh=P256DH, auth=AUTH, max_per_user=2
        )
    with pytest.raises(PushSubscriptionOwnershipConflict):
        storage.upsert_push_subscription(
            user_id="user-2", endpoint=first, p256dh=P256DH, auth=AUTH, max_per_user=2
        )
    assert len(storage.list_push_subscriptions("user-1")) == 2
    assert storage.list_push_subscriptions("user-2") == []


def test_push_storage_quota_is_atomic_under_concurrent_inserts(tmp_path):
    storage = TradingStorage(str(tmp_path / "subscriptions-race.db"), migrate_json=False)
    barrier = threading.Barrier(2)

    def insert(suffix: str):
        barrier.wait()
        try:
            return storage.upsert_push_subscription(
                user_id="user-1",
                endpoint=f"https://fcm.googleapis.com/fcm/send/{suffix}",
                p256dh=P256DH,
                auth=AUTH,
                max_per_user=1,
            )
        except PushSubscriptionLimitExceeded:
            return "limited"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(insert, ("one", "two")))

    assert sorted(results, key=str) == [True, "limited"]
    assert len(storage.list_push_subscriptions("user-1")) == 1


def test_push_subscription_api_returns_stable_errors_and_enforces_limit(
    tmp_path, monkeypatch
):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "push-api.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", P256DH)
    monkeypatch.setenv("WEB_PUSH_MAX_SUBSCRIPTIONS_PER_USER", "1")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None
    )

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        _login(client)
        oversized = client.post(
            "/alerts/push/subscriptions",
            content=b"{" + b" " * 9000,
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        assert oversized.json()["code"] == "PUSH_PAYLOAD_TOO_LARGE"

        invalid = client.post(
            "/alerts/push/subscriptions",
            json={
                "endpoint": "https://127.0.0.1/internal",
                "keys": {"p256dh": P256DH, "auth": AUTH},
            },
        )
        assert invalid.status_code == 400
        assert invalid.json()["code"] == "PUSH_ENDPOINT_NOT_ALLOWED"

        endpoint = "https://fcm.googleapis.com/fcm/send/one"
        created = client.post(
            "/alerts/push/subscriptions",
            json={"endpoint": endpoint, "keys": {"p256dh": P256DH, "auth": AUTH}},
        )
        assert created.status_code == 200
        assert created.json() == {"ok": True, "created": True}
        updated = client.post(
            "/alerts/push/subscriptions",
            json={"endpoint": endpoint, "keys": {"p256dh": P256DH, "auth": AUTH}},
        )
        assert updated.json() == {"ok": True, "created": False}

        limited = client.post(
            "/alerts/push/subscriptions",
            json={
                "endpoint": "https://fcm.googleapis.com/fcm/send/two",
                "keys": {"p256dh": P256DH, "auth": AUTH},
            },
        )
        assert limited.status_code == 409
        assert limited.json()["code"] == "PUSH_SUBSCRIPTION_LIMIT"

        removed = client.request(
            "DELETE", "/alerts/push/subscriptions", json={"endpoint": endpoint}
        )
        assert removed.json() == {"ok": True, "deleted": True}


def test_push_subscription_api_never_exposes_storage_exception(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "push-api-error.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("WEB_PUSH_VAPID_PRIVATE_KEY", VAPID_PRIVATE)
    monkeypatch.setenv("WEB_PUSH_VAPID_PUBLIC_KEY", P256DH)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None
    )

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        _login(client)
        monkeypatch.setattr(
            TradingStorage,
            "upsert_push_subscription",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                RuntimeError("secret database path /private/noa.db")
            ),
        )
        response = client.post(
            "/alerts/push/subscriptions",
            json={
                "endpoint": "https://fcm.googleapis.com/fcm/send/one",
                "keys": {"p256dh": P256DH, "auth": AUTH},
            },
        )
        assert response.status_code == 503
        assert response.json()["code"] == "PUSH_STORAGE_UNAVAILABLE"
        assert "secret database path" not in response.text
