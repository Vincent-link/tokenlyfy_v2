from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet

import importlib
import pytest

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage


USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"


@pytest.fixture
def cost_basis_client(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "cost-basis.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_solana_rpc", lambda *_args, **_kwargs: [])
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    uid, address = _login(client, SigningKey.generate())
    storage = TradingStorage(str(db_path), migrate_json=False)
    storage.upsert_wallet_activities(user_id=uid, wallet_address=address, activities=[{
        'signature': 'deposit', 'block_time': 1700000000, 'type': 'Send', 'status': 'Success',
        'fee_evidence_version': 1, 'wallet_fee_lamports': 0,
        'asset_deltas': [{'mint': CATE, 'symbol': 'CATE', 'amount': '10'}],
    }])
    storage.update_profile(uid, wallet_tokens_snapshot={f'solana:{address}': [
        {'mint': CATE, 'symbol': 'CATE', 'amount_human': '10', 'usd_estimate': '20'},
    ]})
    return client, storage, uid, address, app_module


def test_cost_basis_save_recomputes_without_changing_chain_record(cost_basis_client):
    client, storage, uid, address, _ = cost_basis_client
    before = storage.list_wallet_activities(user_id=uid, wallet_address=address)
    response = client.post('/wallet/cost-basis', json={
        'signature': 'deposit', 'mint': CATE, 'cost_usd': '12.50', 'note': '交易所买入记录',
    })
    assert response.status_code == 200
    assert client.get('/wallet/cost-basis').json()['items'][0]['cost_usd'] == '12.50'
    result = client.get('/wallet/activities', params={'offset': 1}).json()['analytics']
    assert result['summary']['known_net_pnl_usd'] == 7.5
    assert result['enrichment']['manual_cost_count'] == 1
    assert storage.list_wallet_activities(user_id=uid, wallet_address=address) == before
    assert client.post('/wallet/cost-basis', json={
        'signature': 'deposit', 'mint': CATE, 'cost_usd': None,
    }).status_code == 200
    assert client.get('/wallet/cost-basis').json()['items'][0]['cost_usd'] is None


@pytest.mark.parametrize('cost', ['NaN', 'Infinity', '-1', '1e99', '1e-1000000000', True, {}])
def test_cost_basis_rejects_invalid_values(cost_basis_client, cost):
    client, *_ = cost_basis_client
    assert client.post('/wallet/cost-basis', json={
        'signature': 'deposit', 'mint': CATE, 'cost_usd': cost,
    }).status_code == 400


def test_cost_basis_rejects_other_wallet_and_nonexistent_record(cost_basis_client):
    client, storage, uid, address, _ = cost_basis_client
    assert client.post('/wallet/cost-basis', json={
        'user_id': 'someone-else', 'signature': 'deposit', 'mint': CATE, 'cost_usd': '1',
    }).status_code == 403
    assert client.post('/wallet/cost-basis', json={
        'signature': 'not-mine', 'mint': CATE, 'cost_usd': '1',
    }).status_code == 404
    assert storage.list_wallet_cost_basis(uid, address) == []
    _login(client, SigningKey.generate())
    assert client.get('/wallet/cost-basis').json()['items'] == []
    assert client.post('/wallet/cost-basis', json={
        'signature': 'deposit', 'mint': CATE, 'cost_usd': '1',
    }).status_code == 404


def test_automatic_history_continues_saved_cursor_and_marks_actual_end(cost_basis_client, monkeypatch):
    client, storage, uid, address, app_module = cost_basis_client
    storage.update_wallet_activity_sync(user_id=uid, wallet_address=address,
        newest_signature='deposit', oldest_signature='deposit', oldest_block_time=1700000000,
        history_complete=False)
    calls = []
    def rpc(method, params):
        calls.append((method, params))
        return []
    monkeypatch.setattr(_noa_api_services_wallet, '_solana_rpc', rpc)
    payload = client.get('/wallet/activities', params={'complete_history': 1}).json()
    assert calls == [('getSignaturesForAddress', [address, {'limit': 50, 'before': 'deposit'}])]
    assert payload['sync']['history_complete'] is True
    assert payload['sync']['synced_count'] == 1


def _login(client: TestClient, signing_key: SigningKey) -> tuple[str, str]:
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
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
    client.headers.update({"Origin": "http://localhost:5173"})
    return linked.json()["user_id"], address


def test_wallet_activities_returns_verified_source_and_pnl(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "portfolio-analytics.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)

    tx_signature = "verified-noa-swap"
    address_box = {"value": ""}

    def fake_rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": tx_signature, "err": None, "blockTime": 1_700_000_000}]
        if _params[0] != tx_signature:
            return None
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

    monkeypatch.setattr(_noa_api_services_wallet, "_solana_rpc", fake_rpc)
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
    storage.upsert_wallet_activities(
        user_id=user_id,
        wallet_address=address,
        activities=[{
            "id": "older-transfer",
            "signature": "older-transfer",
            "block_time": 1_699_999_999,
            "status": "Success",
            "type": "Transaction",
            "asset_deltas": [],
        }],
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
    assert payload["sync"]["synced_count"] == 2
    assert payload["analytics"]["history_transaction_count"] == 2
    assert payload["analytics"]["coverage"]["analytics_count"] == 2
    assert payload["analytics"]["history_complete"] is True
    assert payload["sync_status"] == "fresh"
    assert payload["from_cache"] is False
    assert payload["as_of"] == payload["sync"]["updated_at"]

    monkeypatch.setattr(
        _noa_api_services_wallet,
        "_solana_rpc",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("rpc offline")),
    )
    cached = client.get("/wallet/activities", params={"limit": 10})
    assert cached.status_code == 200
    assert cached.json()["from_cache"] is True
    assert cached.json()["sync_status"] == "error"
    assert cached.json()["as_of"] == cached.json()["sync"]["updated_at"]
    assert cached.json()["activities"][0]["signature"] == tx_signature


def test_refresh_repairs_old_fee_evidence_incrementally_without_refetching_completed_rows(tmp_path, monkeypatch):
    from tests.api.test_chat_runtime_guards import _configured_app

    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setenv("SOLANA_ACTIVITY_ENRICH_LIMIT", "1")
    address_box = {}
    calls = []

    def rpc(method, params):
        calls.append((method, params))
        if method == "getSignaturesForAddress":
            return [{"signature": "new", "err": None, "blockTime": 300}]
        assert method == "getTransaction"
        signature = params[0]
        address = address_box["value"]
        payer = "fee-sponsor" if signature == "sponsored" else address
        fee = 7_000 if signature == "failed" else 5_000
        return {
            "transaction": {"message": {"accountKeys": [payer] if payer == address else [payer, address]}},
            "meta": {
                "err": {"InstructionError": [0, "failure"]} if signature == "failed" else None,
                "fee": fee,
                "preBalances": [1_000_000, 500_000] if payer != address else [1_000_000],
                "postBalances": [1_000_000 - fee, 500_000] if payer != address else [1_000_000 - fee],
                "preTokenBalances": [], "postTokenBalances": [],
            },
        }

    monkeypatch.setattr(_noa_api_services_wallet, "_solana_rpc", rpc)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        user_id, address = _login(client, SigningKey.generate())
        address_box["value"] = address
        storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
        storage.upsert_wallet_activities(user_id=user_id, wallet_address=address, activities=[
            {"id": signature, "signature": signature, "block_time": timestamp,
             "status": "Failed" if signature == "failed" else "Success", "type": "Transaction",
             "asset_deltas": [], "fee_lamports": 0}
            for signature, timestamp in [("failed", 200), ("sponsored", 100)]
        ])
        for unknown_count in (2, 1, 0):
            result = client.get("/wallet/activities", params={"limit": 100})
            assert result.status_code == 200
            payload = result.json()
            assert payload["analytics"]["fees"]["unknown_count"] == unknown_count
            assert payload["analytics"]["summary"]["net_pnl_usd"] is None
        fees = payload["analytics"]["fees"]
        assert fees["paid_sol"] == 0.000012
        assert fees["paid_count"] == 2
        assert fees["unpriced_count"] == 2
        assert fees["total_usd"] is None
        by_signature = {row["signature"]: row for row in payload["activities"]}
        assert by_signature["failed"]["status"] == "Failed"
        assert by_signature["failed"]["wallet_fee_lamports"] == 7_000
        assert by_signature["sponsored"]["wallet_fee_lamports"] == 0
        assert [params[0] for method, params in calls if method == "getTransaction"] == ["new", "failed", "sponsored"]
        calls.clear()
        page = client.get("/wallet/activities", params={"limit": 1, "offset": 1}).json()
        assert page["from_cache"] is True and not calls
        assert page["analytics"]["fees"]["paid_sol"] == 0.000012


def test_portfolio_analytics_parses_comma_formatted_usd_estimates():
    from hello_agents.api.portfolio_analytics import SOL_MINT, calculate_portfolio_analytics

    analytics = calculate_portfolio_analytics(
        token_rows=[
            {
                "mint": SOL_MINT,
                "symbol": "SOL",
                "amount_human": "10",
                "usd_estimate": "1,500.00",
            }
        ],
        activities=[
            {
                "signature": "buy-sol-large",
                "block_time": 1_700_000_000,
                "status": "Success",
                "type": "Swap",
                "fee_lamports": 0,
                "wallet_fee_lamports": 0,
                "asset_deltas": [
                    {"mint": USDT, "symbol": "USDT", "amount": "-1200"},
                    {"mint": SOL_MINT, "symbol": "SOL", "amount": "10"},
                ],
            }
        ],
    )

    assert analytics["summary"]["unrealized_pnl_usd"] == 300.0
    assert analytics["summary"]["known_cost_position_value_usd"] == 1500.0
    assert analytics["tokens"][0]["cost_basis_status"] == "complete"
    assert analytics["tokens"][0]["current_price_usd"] == 150.0
    assert analytics["tokens"][0]["unrealized_pnl_usd"] == 300.0
    assert analytics["tokens"][0]["pnl_percent"] == 25.0

    from hello_agents.api.portfolio_analytics import _finite_decimal

    assert str(_finite_decimal("12,345,678.90")) == "12345678.90"
    assert _finite_decimal("1,,234.56") is None
    assert _finite_decimal("1,23.45") is None

