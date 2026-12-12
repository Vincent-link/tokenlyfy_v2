import hello_agents.api.services.wallet as _noa_api_services_wallet
from pathlib import Path
import importlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import base58
import pytest
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.wallet_auth import WalletAuthStore


def _store(tmp_path: Path) -> tuple[TradingStorage, WalletAuthStore]:
    storage = TradingStorage(db_path=str(tmp_path / "auth.db"), migrate_json=False)
    auth = WalletAuthStore(storage, allowed_origins=["http://localhost:5173", "https://app.tokenlyfy.test"])
    return storage, auth


def test_siws_challenges_are_domain_bound_and_can_coexist(tmp_path: Path):
    _storage, auth = _store(tmp_path)
    address = "11111111111111111111111111111111"

    first = auth.create_nonce(address, origin="http://localhost:5173")
    second = auth.create_nonce(address, origin="http://localhost:5173")

    assert first["challenge_id"] != second["challenge_id"]
    assert first["message"].startswith("localhost:5173 wants you to sign in")
    assert first["sign_in_input"]["domain"] == "localhost:5173"
    assert "Expiration Time:" in first["message"]
    assert auth.validate_signed_message(
        address,
        first["message"],
        challenge_id=first["challenge_id"],
    )
    assert auth.validate_signed_message(
        address,
        second["message"],
        challenge_id=second["challenge_id"],
    )

    auth.consume_nonce(address, challenge_id=first["challenge_id"])
    assert not auth.validate_signed_message(
        address,
        first["message"],
        challenge_id=first["challenge_id"],
    )
    assert auth.validate_signed_message(
        address,
        second["message"],
        challenge_id=second["challenge_id"],
    )


def test_signed_challenge_is_consumed_atomically_once(tmp_path: Path):
    _storage, auth = _store(tmp_path)
    address = "11111111111111111111111111111111"
    challenge = auth.create_nonce(address, origin="http://localhost:5173")

    def consume() -> bool:
        return auth.consume_signed_challenge(
            address,
            challenge["message"],
            challenge_id=challenge["challenge_id"],
            origin="http://localhost:5173",
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _index: consume(), range(8)))

    assert results.count(True) == 1
    assert results.count(False) == 7


def test_siws_rejects_untrusted_or_insecure_origin(tmp_path: Path):
    _storage, auth = _store(tmp_path)
    with pytest.raises(ValueError, match="允许列表"):
        auth.create_nonce("11111111111111111111111111111111", origin="https://evil.example")
    with pytest.raises(ValueError, match="HTTPS"):
        auth.create_nonce("11111111111111111111111111111111", origin="http://app.tokenlyfy.test")
    with pytest.raises(ValueError, match="地址格式"):
        auth.create_nonce("not-a-solana-address", origin="http://localhost:5173")


def test_session_token_is_hashed_at_rest(tmp_path: Path):
    storage, auth = _store(tmp_path)
    created = auth.create_session("addr_sol_test", "11111111111111111111111111111111")
    raw = created["auth_token"]
    with storage._connect() as conn:
        row = conn.execute("SELECT token FROM wallet_auth_sessions").fetchone()
    assert row["token"].startswith("sha256:")
    assert raw not in row["token"]
    assert auth.get_session(raw, touch=True)["user_id"] == "addr_sol_test"


def test_legacy_plaintext_sessions_are_invalidated_on_startup(tmp_path: Path):
    storage = TradingStorage(db_path=str(tmp_path / "legacy-auth.db"), migrate_json=False)
    first = WalletAuthStore(storage, allowed_origins=["http://localhost:5173"])
    now = datetime.now(timezone.utc)
    legacy_token = "legacy-plaintext-session-token"
    with storage._connect() as conn:
        conn.execute(
            """
            INSERT INTO wallet_auth_sessions (
                token, user_id, address, created_at, last_seen_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                legacy_token,
                "legacy-user",
                "11111111111111111111111111111111",
                now.isoformat(),
                now.isoformat(),
                (now + timedelta(days=1)).isoformat(),
            ),
        )
        conn.commit()

    with storage._connect() as conn:
        assert conn.execute(
            "SELECT 1 FROM wallet_auth_sessions WHERE token = ?",
            (legacy_token,),
        ).fetchone() is not None
    restarted = WalletAuthStore(storage, allowed_origins=["http://localhost:5173"])
    assert restarted.get_session(legacy_token) is None
    with storage._connect() as conn:
        assert conn.execute(
            "SELECT 1 FROM wallet_auth_sessions WHERE token = ?",
            (legacy_token,),
        ).fetchone() is None


def test_session_is_revoked_after_idle_timeout(tmp_path: Path, monkeypatch):
    wallet_auth = importlib.import_module("hello_agents.api.wallet_auth")
    monkeypatch.setattr(wallet_auth, "SESSION_IDLE_TTL_MINUTES", 60)
    storage, auth = _store(tmp_path)
    created = auth.create_session("addr_sol_test", "11111111111111111111111111111111")
    stale = (datetime.now(timezone.utc) - timedelta(minutes=61)).isoformat()
    with storage._connect() as conn:
        conn.execute("UPDATE wallet_auth_sessions SET last_seen_at = ?", (stale,))
        conn.commit()

    assert auth.get_session(created["auth_token"]) is None


def test_active_session_refreshes_last_seen_timestamp(tmp_path: Path, monkeypatch):
    wallet_auth = importlib.import_module("hello_agents.api.wallet_auth")
    monkeypatch.setattr(wallet_auth, "SESSION_IDLE_TTL_MINUTES", 60)
    storage, auth = _store(tmp_path)
    created = auth.create_session("addr_sol_test", "11111111111111111111111111111111")
    previous = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    with storage._connect() as conn:
        conn.execute("UPDATE wallet_auth_sessions SET last_seen_at = ?", (previous,))
        conn.commit()

    assert auth.get_session(created["auth_token"], touch=True)["user_id"] == "addr_sol_test"
    with storage._connect() as conn:
        refreshed = conn.execute("SELECT last_seen_at FROM wallet_auth_sessions").fetchone()["last_seen_at"]
    assert refreshed > previous


def test_authenticated_background_request_does_not_refresh_idle_timestamp(tmp_path: Path, monkeypatch):
    wallet_auth = importlib.import_module("hello_agents.api.wallet_auth")
    monkeypatch.setattr(wallet_auth, "SESSION_IDLE_TTL_MINUTES", 60)
    storage, auth = _store(tmp_path)
    created = auth.create_session("addr_sol_test", "11111111111111111111111111111111")
    previous = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    with storage._connect() as conn:
        conn.execute("UPDATE wallet_auth_sessions SET last_seen_at = ?", (previous,))
        conn.commit()

    assert auth.get_session(created["auth_token"])["user_id"] == "addr_sol_test"
    with storage._connect() as conn:
        unchanged = conn.execute("SELECT last_seen_at FROM wallet_auth_sessions").fetchone()["last_seen_at"]
    assert unchanged == previous


def test_wallet_login_uses_http_only_cookie_and_logout_revokes_it(tmp_path: Path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0")
    monkeypatch.setenv("LLM_API_KEY", "your-api-key-here")
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)

    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert nonce.status_code == 200
    assert nonce.headers["cache-control"] == "no-store"
    challenge = nonce.json()
    signature = base58.b58encode(signing_key.sign(challenge["message"].encode()).signature).decode()

    linked = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": challenge["message"],
            "signature": signature,
            "challenge_id": challenge["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["auth_token"] is None
    set_cookie = linked.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    session = client.get("/wallet/auth/session")
    assert session.status_code == 200
    assert session.json()["address"] == address
    missing_origin = client.post("/wallet/auth/logout")
    assert missing_origin.status_code == 403
    assert missing_origin.json()["code"] == "CSRF_ORIGIN_REJECTED"
    rejected = client.post("/wallet/auth/logout", headers={"Origin": "https://evil.example"})
    assert rejected.status_code == 403
    assert rejected.json()["code"] == "CSRF_ORIGIN_REJECTED"
    assert client.get("/wallet/auth/session").status_code == 200
    assert client.post(
        "/wallet/auth/logout",
        headers={"Origin": "http://localhost:5173"},
    ).status_code == 200
    assert client.get("/wallet/auth/session").status_code == 401
