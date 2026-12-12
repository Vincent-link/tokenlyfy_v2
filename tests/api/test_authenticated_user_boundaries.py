from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet

import importlib

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey


def _login(client: TestClient) -> str:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce_response = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert nonce_response.status_code == 200
    nonce = nonce_response.json()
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


def test_wallet_owned_routes_reject_client_identity_override(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "boundaries.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    app = app_module.create_app()
    client = TestClient(app, base_url="http://localhost:5173")
    own_user_id = _login(client)
    other_user_id = "addr_sol_11111111111111111111111111111111"
    assert other_user_id != own_user_id

    assert client.get(
        "/wallet/portfolio",
        params={"user_id": other_user_id, "refresh": 0},
    ).status_code == 403
    assert client.get(
        "/wallet/portfolio",
        params={"refresh": 0},
        headers={"x-user-id": other_user_id},
    ).status_code == 403
    assert client.get(
        "/wallet/activities",
        params={"user_id": other_user_id},
    ).status_code == 403
    assert client.get(
        "/wallet/activities",
        headers={"x-user-id": other_user_id},
    ).status_code == 403
    assert client.get(
        "/user/context",
        params={"user_id": other_user_id},
    ).status_code == 403


def test_user_context_requires_wallet_session(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "context-auth.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")

    response = client.get(
        "/user/context",
        params={"user_id": "addr_sol_11111111111111111111111111111111"},
    )
    assert response.status_code == 401


def test_wallet_link_rejects_unsigned_secondary_connections(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "single-wallet.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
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
            "connections": [
                {"chain_id": "solana", "address": address},
                {"chain_id": "solana", "address": "11111111111111111111111111111111"},
            ],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 400
    assert "一个已签名" in response.json()["error"]
