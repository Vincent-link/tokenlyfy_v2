from __future__ import annotations

import importlib

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage


USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"


def _login(client: TestClient, signing_key: SigningKey) -> tuple[str, str]:
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.get(
        "/wallet/auth/nonce",
        params={"address": address},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    signature = base58.b58encode(signing_key.sign(nonce["message"].encode()).signature).decode()
    linked = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    return linked.json()["user_id"], address


def test_wallet_activities_returns_verified_source_and_pnl(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "portfolio-analytics.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)

    tx_signature = "verified-noa-swap"
    address_box = {"value": ""}

    def fake_rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": tx_signature, "err": None, "blockTime": 1_700_000_000}]
        return {
            "transaction": {"message": {"accountKeys": [address_box["value"]]}},
            "meta": {
                "err": None,
                "fee": 5_000,
                "preTokenBalances": [{
                    "owner": address_box["value"],
                    "mint": USDT,
                    "uiTokenAmount": {"uiAmountString": "5", "decimals": 6},
                }],
                "postTokenBalances": [
                    {
                        "owner": address_box["value"],
                        "mint": USDT,
                        "uiTokenAmount": {"uiAmountString": "0", "decimals": 6},
                    },
                    {
                        "owner": address_box["value"],
                        "mint": CATE,
                        "uiTokenAmount": {"uiAmountString": "200", "decimals": 6},
                    },
                ],
            },
        }

    monkeypatch.setattr(app_module, "_solana_rpc", fake_rpc)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id, address = _login(client, SigningKey.generate())
    address_box["value"] = address

    storage = TradingStorage(str(db_path), migrate_json=False)
    chain_key = f"solana:{address}"
    storage.update_profile(
        user_id,
        wallet_tokens_snapshot={chain_key: [{
            "kind": "token",
            "symbol": "CATE",
            "name": "Cate",
            "amount_human": "200",
            "usd_estimate": "6",
            "logo_uri": None,
            "mint": CATE,
        }]},
    )
    storage.record_trade_attribution(
        signature=tx_signature,
        user_id=user_id,
        wallet_address=address,
    )

    response = client.get("/wallet/activities", params={"user_id": user_id, "limit": 10})
    assert response.status_code == 200
    payload = response.json()
    assert payload["activities"][0]["source"] == "noa_assisted"
    assert payload["activities"][0]["source_label"] == "Noa 辅助"
    token = payload["analytics"]["tokens"][0]
    assert token["symbol"] == "CATE"
    assert token["average_cost_usd"] == 0.025
    assert token["unrealized_pnl_usd"] == 1.0
