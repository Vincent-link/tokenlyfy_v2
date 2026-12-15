from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import importlib
import sqlite3
import threading

import base58
import pytest
from fastapi.testclient import TestClient
from nacl.signing import SigningKey


LOCAL_ORIGIN = "http://localhost:5173"
EVIL_ORIGIN = "https://evil.example"


def _create_app(monkeypatch, tmp_path, *, origin: str = LOCAL_ORIGIN, secure_cookie: str = "0"):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "auth-security.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", origin)
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", origin)
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", secure_cookie)
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0")
    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0")
    monkeypatch.setenv("LLM_API_KEY", "your-api-key-here")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    return app_module.create_app(), db_path


def _new_identity() -> tuple[SigningKey, str]:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    return signing_key, address


def _challenge(client: TestClient, address: str, *, origin: str = LOCAL_ORIGIN) -> dict:
    response = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": origin},
        headers={"Origin": origin},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _link(
    client: TestClient,
    signing_key: SigningKey,
    address: str,
    challenge: dict,
    *,
    origin: str = LOCAL_ORIGIN,
):
    signature = base58.b58encode(
        signing_key.sign(challenge["message"].encode()).signature
    ).decode()
    return client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": challenge["message"],
            "signature": signature,
            "challenge_id": challenge["challenge_id"],
        },
        headers={"Origin": origin},
    )


def _login(client: TestClient, *, origin: str = LOCAL_ORIGIN) -> tuple[str, str]:
    signing_key, address = _new_identity()
    linked = _link(client, signing_key, address, _challenge(client, address, origin=origin), origin=origin)
    assert linked.status_code == 200, linked.text
    token = client.cookies.get("tokenlyfy_session")
    assert token
    return address, token


def _session_row(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT token, user_id, address, created_at, last_seen_at, expires_at "
            "FROM wallet_auth_sessions LIMIT 1"
        ).fetchone()


def _update_session(db_path, **values: str) -> None:
    assignments = ", ".join(f"{name} = ?" for name in values)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            f"UPDATE wallet_auth_sessions SET {assignments}",  # noqa: S608 - fixed test column names
            tuple(values.values()),
        )
        conn.commit()


def _assert_security_headers(response) -> None:
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("origin", [None, "null", EVIL_ORIGIN])
def test_cookie_authenticated_unsafe_methods_require_trusted_origin(
    method, origin, monkeypatch, tmp_path
):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    headers = {} if origin is None else {"Origin": origin}

    response = client.request(method, "/wallet/auth/logout", headers=headers)

    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_ORIGIN_REJECTED"
    _assert_security_headers(response)
    assert client.get("/wallet/auth/session").status_code == 200


def test_cookie_authenticated_safe_get_does_not_require_origin(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    address, _token = _login(client)

    response = client.get("/wallet/auth/session")

    assert response.status_code == 200
    assert response.json()["address"] == address
    assert response.headers["cache-control"] == "no-store"
    _assert_security_headers(response)


def test_trusted_origin_is_normalised_before_csrf_comparison(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path, origin=f"{LOCAL_ORIGIN}/")
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)

    response = client.post(
        "/wallet/auth/logout",
        headers={"Origin": f"{LOCAL_ORIGIN}/"},
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_bearer_only_api_client_is_not_subject_to_browser_csrf_check(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    browser = TestClient(app, base_url=LOCAL_ORIGIN)
    _address, token = _login(browser)
    api_client = TestClient(app, base_url=LOCAL_ORIGIN)

    response = api_client.post(
        "/wallet/auth/logout",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert browser.get("/wallet/auth/session").status_code == 401


def test_cors_preflight_is_not_mistaken_for_cookie_write(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)

    response = client.options(
        "/wallet/auth/logout",
        headers={
            "Origin": LOCAL_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == LOCAL_ORIGIN


def test_login_cookie_is_http_only_secure_and_never_exposes_bearer(monkeypatch, tmp_path):
    secure_origin = "https://app.tokenlyfy.test"
    app, _db_path = _create_app(
        monkeypatch,
        tmp_path,
        origin=secure_origin,
        secure_cookie="1",
    )
    client = TestClient(app, base_url=secure_origin)
    signing_key, address = _new_identity()

    linked = _link(
        client,
        signing_key,
        address,
        _challenge(client, address, origin=secure_origin),
        origin=secure_origin,
    )

    assert linked.status_code == 200, linked.text
    assert linked.json()["auth_token"] is None
    cookie = linked.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "secure" in cookie
    assert "samesite=lax" in cookie
    assert "path=/" in cookie
    assert linked.headers["cache-control"] == "no-store"


def test_logout_revokes_server_session_and_expires_cookie(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)

    response = client.post("/wallet/auth/logout", headers={"Origin": LOCAL_ORIGIN})

    assert response.status_code == 200
    assert "tokenlyfy_session=\"\"" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert _session_row(db_path) is None
    assert client.get("/wallet/auth/session").status_code == 401


def test_explicit_session_heartbeat_refreshes_idle_timestamp(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    previous = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    _update_session(db_path, last_seen_at=previous)

    response = client.get("/wallet/auth/session")

    assert response.status_code == 200
    assert _session_row(db_path)["last_seen_at"] > previous


def test_recent_session_heartbeat_stays_read_only_without_sqlite_write(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    recent = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    _update_session(db_path, last_seen_at=recent)

    response = client.get("/wallet/auth/session")

    assert response.status_code == 200
    assert _session_row(db_path)["last_seen_at"] == recent


def test_auth_session_unavailable_logs_redacted_warning_and_returns_503(
    monkeypatch, tmp_path, caplog
):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _address, token = _login(client)

    def broken_get_session(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(app.state.services.auth_store, "get_session", broken_get_session)
    with caplog.at_level("WARNING"):
        session_res = client.get("/wallet/auth/session")
        alerts_res = client.get("/alerts")

    assert session_res.status_code == 503
    assert session_res.json()["code"] == "AUTH_UNAVAILABLE"
    assert alerts_res.status_code == 503
    assert alerts_res.json()["code"] == "SERVICE_UNAVAILABLE"
    assert "wallet_auth_session_unavailable exception_type=OperationalError" in caplog.text
    assert "database_request_unavailable path=/alerts exception_type=OperationalError" in caplog.text
    assert token not in caplog.text


def test_background_authenticated_get_does_not_extend_idle_session(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    previous = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    _update_session(db_path, last_seen_at=previous)

    response = client.get("/alerts")

    assert response.status_code == 200
    assert _session_row(db_path)["last_seen_at"] == previous


def test_background_poll_cannot_revive_idle_expired_session(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    stale = (datetime.now(timezone.utc) - timedelta(minutes=61)).isoformat()
    _update_session(db_path, last_seen_at=stale)

    assert client.get("/alerts").status_code == 401
    assert client.get("/wallet/auth/session").status_code == 401
    # Reads reject expired sessions without taking the global SQLite write lock.
    assert _session_row(db_path)["last_seen_at"] == stale


def test_absolute_expiry_cannot_be_extended_by_session_heartbeat(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    _update_session(db_path, expires_at=expired)

    assert client.get("/wallet/auth/session").status_code == 401
    assert _session_row(db_path)["expires_at"] == expired


def test_signed_nonce_is_single_use(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    signing_key, address = _new_identity()
    challenge = _challenge(client, address)

    first = _link(client, signing_key, address, challenge)
    replay = _link(client, signing_key, address, challenge)

    assert first.status_code == 200
    assert replay.status_code == 400
    assert "nonce" in replay.json()["error"]


def test_concurrent_signed_nonce_only_creates_one_session(monkeypatch, tmp_path):
    wallet_auth = importlib.import_module("hello_agents.api.wallet_auth")
    original_validate = wallet_auth.WalletAuthStore.validate_signed_message
    both_validated = threading.Barrier(2)

    def coordinated_validate(self, *args, **kwargs):
        valid = original_validate(self, *args, **kwargs)
        if valid:
            both_validated.wait(timeout=5)
        return valid

    monkeypatch.setattr(
        wallet_auth.WalletAuthStore,
        "validate_signed_message",
        coordinated_validate,
    )
    app, db_path = _create_app(monkeypatch, tmp_path)
    setup_client = TestClient(app, base_url=LOCAL_ORIGIN)
    signing_key, address = _new_identity()
    challenge = _challenge(setup_client, address)

    def submit_link(_index: int):
        client = TestClient(app, base_url=LOCAL_ORIGIN)
        return _link(client, signing_key, address, challenge)

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(submit_link, range(2)))

    assert sorted(response.status_code for response in responses) == [200, 400]
    with sqlite3.connect(db_path) as conn:
        session_count = conn.execute("SELECT COUNT(*) FROM wallet_auth_sessions").fetchone()[0]
    assert session_count == 1


def test_expired_nonce_is_rejected_even_with_valid_signature(monkeypatch, tmp_path):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    signing_key, address = _new_identity()
    challenge = _challenge(client, address)
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE wallet_auth_challenges SET expires_at = ? WHERE challenge_id = ?",
            (expired, challenge["challenge_id"]),
        )
        conn.commit()

    response = _link(client, signing_key, address, challenge)

    assert response.status_code == 400
    assert "nonce" in response.json()["error"]


def test_signature_from_different_wallet_is_rejected(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _right_key, address = _new_identity()
    wrong_key, _wrong_address = _new_identity()
    challenge = _challenge(client, address)

    response = _link(client, wrong_key, address, challenge)

    assert response.status_code == 401
    assert "签名验证失败" in response.json()["error"]


@pytest.mark.parametrize("link_origin", [None, EVIL_ORIGIN])
def test_wallet_link_is_bound_to_the_origin_in_the_signed_challenge(
    link_origin, monkeypatch, tmp_path
):
    app, db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    signing_key, address = _new_identity()
    challenge = _challenge(client, address)
    signature = base58.b58encode(
        signing_key.sign(challenge["message"].encode()).signature
    ).decode()
    headers = {} if link_origin is None else {"Origin": link_origin}

    response = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": challenge["message"],
            "signature": signature,
            "challenge_id": challenge["challenge_id"],
        },
        headers=headers,
    )

    assert response.status_code == 400
    assert _session_row(db_path) is None


def test_bad_signature_does_not_consume_nonce_and_user_can_retry(monkeypatch, tmp_path):
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    signing_key, address = _new_identity()
    wrong_key, _wrong_address = _new_identity()
    challenge = _challenge(client, address)

    rejected = _link(client, wrong_key, address, challenge)
    accepted = _link(client, signing_key, address, challenge)

    assert rejected.status_code == 401
    assert accepted.status_code == 200


def test_trusted_host_runs_outside_csrf_and_dev_bypass_rejects_forwarded_ip(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TRUSTED_HOSTS", "localhost,127.0.0.1")
    app, _db_path = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=LOCAL_ORIGIN)
    _login(client)

    bad_host = client.post(
        "/wallet/auth/logout",
        headers={"Host": "evil.invalid", "Origin": EVIL_ORIGIN},
    )
    assert bad_host.status_code == 400

    bad_csrf = client.post("/wallet/auth/logout", headers={"Origin": EVIL_ORIGIN})
    assert bad_csrf.status_code == 403
    assert bad_csrf.headers.get("permissions-policy") == "camera=(), microphone=(), geolocation=()"

    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "1")
    fake_proxied_req = type(
        "Req",
        (),
        {
            "client": type("Client", (), {"host": "127.0.0.1"})(),
            "headers": {"x-forwarded-for": "203.0.113.10"},
        },
    )()
    assert (
        _noa_api_configuration._allow_local_dev_auth_bypass(
            fake_proxied_req, _noa_api_configuration.LOCAL_DEV_SIGNATURE
        )
        is False
    )
