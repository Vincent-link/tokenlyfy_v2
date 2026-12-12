from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.wallet as _noa_wallet

import importlib

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.wallet.balance_types import ChainId
from hello_agents.wallet.registry import ChainFetcherRegistry


PRIVATE_RPC_URL = "https://rpc.private.invalid/?api-key=PRIVATE_RPC_SENTINEL"
PRIVATE_ADDRESS = "PrivateWalletAddressSentinel111111111111111111111"


class _ExplodingFetcher:
    chain_id = ChainId.SOLANA

    def fetch(self, _address: str):
        raise RuntimeError(f"provider failed at {PRIVATE_RPC_URL} for {PRIVATE_ADDRESS}")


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


def test_portfolio_response_does_not_expose_fetcher_exception_details(
    tmp_path, monkeypatch
):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "wallet-privacy.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    registry = ChainFetcherRegistry()
    registry.register(_ExplodingFetcher())
    monkeypatch.setattr(_noa_wallet, "create_default_registry", lambda: registry)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    response = client.get(
        "/wallet/portfolio",
        params={"user_id": user_id, "refresh": 1},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["errors"] == [
        "[WALLET_BALANCE_FETCH_FAILED] Solana 链余额暂时无法获取，请稍后重试。"
    ]
    assert payload["sync_status"] == "error"
    assert PRIVATE_RPC_URL not in response.text
    assert "PRIVATE_RPC_SENTINEL" not in response.text
    assert PRIVATE_ADDRESS not in response.text
