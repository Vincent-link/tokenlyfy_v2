from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.wallet as _noa_wallet

import importlib

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.wallet.balance_types import AggregatedBalance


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


def test_full_rpc_failure_keeps_last_successful_portfolio_snapshot(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "portfolio-cache.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    app = app_module.create_app()
    client = TestClient(app, base_url="http://localhost:5173")
    user_id = _login(client)

    chain_key = user_id.replace("addr_sol_", "solana:")
    cached_tokens = {
        chain_key: [
            {
                "kind": "native",
                "symbol": "SOL",
                "name": "Solana",
                "amount_human": "1.25",
                "usd_estimate": "100.00",
                "logo_uri": None,
                "mint": None,
            }
        ]
    }
    storage = TradingStorage(str(db_path), migrate_json=False)
    storage.update_profile(
        user_id,
        wallet_balance_snapshot={chain_key: "cached portfolio"},
        wallet_tokens_snapshot=cached_tokens,
        wallet_positions_snapshot={},
        wallet_synced_at="2026-08-09T00:00:00+00:00",
    )

    class FailedRegistry:
        def fetch_all_chains(self, connections):
            return AggregatedBalance(connections=connections, errors=["Solana RPC 暂时不可用"])

    monkeypatch.setattr(_noa_wallet, "create_default_registry", lambda: FailedRegistry())
    response = client.get(
        "/wallet/portfolio",
        params={"user_id": user_id, "refresh": 1},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["from_cache"] is True
    assert payload["sync_status"] == "error"
    assert payload["by_chain"] == {chain_key: "cached portfolio"}
    assert payload["by_chain_tokens"] == cached_tokens
    assert payload["synced_at"] == "2026-08-09T00:00:00+00:00"
    assert payload["as_of"] == payload["synced_at"]
    assert payload["coverage"] == {
        "connection_count": 1,
        "chain_count": 1,
        "error_count": 1,
    }

    stored = storage.get_profile(user_id)
    assert stored is not None
    assert stored.wallet_tokens_snapshot == cached_tokens
    assert stored.wallet_synced_at == "2026-08-09T00:00:00+00:00"


def test_jupiter_tokens_v2_enriches_missing_portfolio_metadata(monkeypatch):
    solana_fetcher = importlib.import_module("hello_agents.wallet.solana_fetcher")
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    monkeypatch.setenv("JUPITER_API_KEY", "test-jupiter-key")
    monkeypatch.setattr(solana_fetcher, "_jupiter_v2_lookup_attempted", set())

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return [{
                "id": cate_mint,
                "symbol": "CATE",
                "name": "Cate",
                "icon": "https://cdn.example/cate.webp",
                "decimals": 6,
            }]

    seen = {}

    def fake_get(url, **kwargs):
        seen["url"] = url
        seen.update(kwargs)
        return Response()

    monkeypatch.setattr(solana_fetcher.requests, "get", fake_get)
    result = solana_fetcher._enrich_jupiter_token_meta_for_mints(
        {cate_mint: {"symbol": "", "name": "", "logo_uri": ""}},
        [cate_mint],
    )

    assert seen["url"].endswith("/tokens/v2/search")
    assert seen["params"]["query"] == cate_mint
    assert seen["headers"] == {"x-api-key": "test-jupiter-key"}
    assert result[cate_mint]["symbol"] == "CATE"
    assert result[cate_mint]["name"] == "Cate"
    assert result[cate_mint]["logo_uri"] == "https://cdn.example/cate.webp"
