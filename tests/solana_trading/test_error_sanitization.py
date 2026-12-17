import asyncio
import json

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.routers.solana_trading import _error, build_solana_trading_router
from hello_agents.solana_trading.errors import TradingPolicyError, jupiter_order_error
from hello_agents.solana_trading.jupiter import JupiterError
from hello_agents.solana_trading.service import SolanaTradingService
from hello_agents.solana_trading.storage import TradeIntentStore


PRIVATE_SENTINEL = "PRIVATE-SENTINEL-DO-NOT-PERSIST"
PRIVATE_URL = "https://rpc.invalid/private-key?token=never-expose"


@pytest.fixture(autouse=True)
def _enable_trade_stages_for_unit_tests(monkeypatch):
    for name in (
        "SOLANA_TRADING_ENABLED",
        "SOLANA_TRADE_PIPELINE_V2",
        "SOLANA_PREPARE_ENABLED",
        "SOLANA_SUBMIT_ENABLED",
        "SOLANA_RECONCILE_ENABLED",
    ):
        monkeypatch.setenv(name, "1")


def _store(tmp_path):
    storage = TradingStorage(db_path=str(tmp_path / "sanitization.db"), migrate_json=False)
    return storage, TradeIntentStore(storage)


def _create_submitting_intent(store: TradeIntentStore, *, request_id: str = "request-secure"):
    store.create(
        request_id=request_id,
        user_id="user-1",
        wallet_address="wallet-1",
        input_mint="input-mint",
        output_mint="output-mint",
        amount="100",
        order={
            "transaction": "prepared-transaction",
            "lastValidBlockHeight": 123,
            "errorMessage": PRIVATE_SENTINEL,
            "errorCode": PRIVATE_URL,
            "router": PRIVATE_URL,
            "nested": {"secret": PRIVATE_SENTINEL},
        },
    )
    assert store.mark_submitting(
        request_id,
        "user-1",
        "wallet-1",
        signed_transaction="signed-transaction",
    )


def test_jupiter_order_error_uses_fixed_message_and_whitelisted_details():
    error = jupiter_order_error(
        {
            "errorCode": 1,
            "errorMessage": f"insufficient: {PRIVATE_SENTINEL}",
            "router": PRIVATE_URL,
        },
        input_asset="USDC",
    )

    response = _error(error)
    body = response.body.decode("utf-8")
    assert response.status_code == 400
    payload = json.loads(body)
    assert payload == {
        "ok": False,
        "code": "INSUFFICIENT_INPUT_BALANCE",
        "error": "输入代币余额不足",
        "retryable": False,
        "details": {"provider": "jupiter", "asset": "USDC"},
    }
    assert PRIVATE_SENTINEL not in body
    assert PRIVATE_URL not in body


def test_network_fee_limit_error_keeps_public_reason_and_drops_provider_details():
    response = _error(TradingPolicyError(PRIVATE_SENTINEL, code="NETWORK_FEE_LIMIT_EXCEEDED",
                                        details={"transaction": PRIVATE_SENTINEL, "provider_url": PRIVATE_URL}))
    body = response.body.decode()
    payload = json.loads(body)
    assert payload["code"] == "NETWORK_FEE_LIMIT_EXCEEDED"
    assert "网络费超过系统上限" in payload["error"]
    assert PRIVATE_SENTINEL not in body and PRIVATE_URL not in body


def test_policy_error_details_are_recursively_denied_by_default():
    response = _error(
        TradingPolicyError(
            PRIVATE_SENTINEL,
            code="QUOTE_UNAVAILABLE",
            details={
                "provider": "jupiter",
                "router": PRIVATE_URL,
                "provider_code": PRIVATE_SENTINEL,
                "nested": {"secret": PRIVATE_SENTINEL},
                "asset": "SOL",
                "available": "1.25",
            },
        )
    )
    body = response.body.decode("utf-8")
    payload = json.loads(body)
    assert payload["details"] == {
        "provider": "jupiter",
        "asset": "SOL",
        "available": "1.25",
    }
    assert payload["error"] == "Jupiter 暂时无法为这笔兑换生成可执行报价"
    assert PRIVATE_SENTINEL not in body
    assert PRIVATE_URL not in body


@pytest.mark.parametrize("code", ["TRADING_DISABLED", "PREPARE_DISABLED", "SUBMIT_DISABLED"])
def test_disabled_stages_preserve_503_reason_and_log_only_public_diagnostics(code, caplog):
    response = _error(TradingPolicyError(
        PRIVATE_SENTINEL, code=code, http_status=503, retryable=True,
        details={"private": PRIVATE_URL},
    ), 400)
    assert response.status_code == 503
    assert json.loads(response.body)["code"] == code
    assert f"code={code} status=503" in caplog.text
    assert PRIVATE_SENTINEL not in caplog.text
    assert PRIVATE_URL not in caplog.text


def test_unknown_policy_and_upstream_codes_are_not_reflected():
    policy = _error(
        TradingPolicyError(
            PRIVATE_SENTINEL,
            code=PRIVATE_SENTINEL,
            details={"provider": PRIVATE_URL},
        )
    )
    upstream = _error(
        JupiterError(
            PRIVATE_SENTINEL,
            code=PRIVATE_SENTINEL,
            provider=PRIVATE_URL,
        )
    )

    assert json.loads(policy.body)["code"] == "TRADING_POLICY_ERROR"
    assert json.loads(upstream.body)["code"] == "UPSTREAM_ERROR"
    assert PRIVATE_SENTINEL not in policy.body.decode("utf-8")
    assert PRIVATE_SENTINEL not in upstream.body.decode("utf-8")
    assert PRIVATE_URL not in upstream.body.decode("utf-8")


@pytest.mark.parametrize("reason", ["account_setup", PRIVATE_URL, ["account_setup"], {"secret": PRIVATE_URL}])
def test_route_reason_is_allowlisted_in_response_and_logs(reason, caplog):
    response = _error(TradingPolicyError(
        PRIVATE_SENTINEL, code="TRANSACTION_ROUTE_UNSUPPORTED",
        details={"route_reason": reason, "transaction": PRIVATE_SENTINEL},
    ))
    body = response.body.decode("utf-8")
    expected = {"route_reason": "account_setup"} if reason == "account_setup" else {}
    assert json.loads(body)["details"] == expected
    assert json.loads(body)["retryable"] is False
    assert PRIVATE_URL not in body + caplog.text
    assert PRIVATE_SENTINEL not in body + caplog.text


def test_execute_result_is_whitelisted_before_database_and_public_intent(tmp_path):
    storage, store = _store(tmp_path)
    _create_submitting_intent(store)

    safe = store.finish(
        "request-secure",
        "user-1",
        "wallet-1",
        {
            "status": "Failed",
            "signature": PRIVATE_URL,
            "code": PRIVATE_SENTINEL,
            "errorCode": PRIVATE_URL,
            "error": PRIVATE_SENTINEL,
            "errorMessage": PRIVATE_URL,
            "totalInputAmount": "100",
            "totalOutputAmount": "25.5",
            "nested": {"provider": PRIVATE_SENTINEL, "url": PRIVATE_URL},
        },
        chain_failure=True,
    )

    assert safe == {
        "status": "Failed",
        "totalInputAmount": "100",
        "totalOutputAmount": "25.5",
        "errorCode": "chain_execution_failed",
        "error": "链上交易执行失败，请检查钱包中的交易详情",
    }
    stored = store.get_owned("request-secure", "user-1", "wallet-1")
    assert stored is not None
    assert stored["order"] == {
        "transaction": "prepared-transaction",
        "lastValidBlockHeight": 123,
    }
    assert stored["execute"]["status"] == safe["status"]
    assert stored["execute"]["totalInputAmount"] == safe["totalInputAmount"]
    assert stored["error_code"] == "chain_execution_failed"
    assert stored["error_message"] == "链上交易执行失败，请检查钱包中的交易详情"

    with storage._connect() as conn:
        row = conn.execute(
            "SELECT order_json, execute_json, error_code, error_message "
            "FROM solana_trade_intents WHERE request_id = ?",
            ("request-secure",),
        ).fetchone()
    persisted = json.dumps(dict(row), ensure_ascii=False)
    assert PRIVATE_SENTINEL not in persisted
    assert PRIVATE_URL not in persisted


def test_chain_signature_error_is_reduced_to_stable_failure(tmp_path):
    class FailingStatusClient:
        async def signature_status(self, signature):
            assert signature == "safe-signature"
            return {
                "confirmationStatus": "confirmed",
                "err": {
                    "InstructionError": [0, {"Custom": PRIVATE_SENTINEL}],
                    "provider": PRIVATE_URL,
                },
            }

    storage, store = _store(tmp_path)
    _create_submitting_intent(store)
    store.finish(
        "request-secure",
        "user-1",
        "wallet-1",
        {"status": "Pending", "signature": "safe-signature"},
    )
    service = SolanaTradingService(
        FailingStatusClient(),
        store,
        semantic_validation_available=True,
    )

    intent = asyncio.run(
        service.reconcile_intent(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id="request-secure",
        )
    )
    rendered = json.dumps(intent, ensure_ascii=False)
    assert intent["state"] == "failed"
    assert intent["errorCode"] == "chain_execution_failed"
    assert intent["error"] == "链上交易执行失败，请检查钱包中的交易详情"
    assert PRIVATE_SENTINEL not in rendered
    assert PRIVATE_URL not in rendered

    with storage._connect() as conn:
        row = conn.execute(
            "SELECT execute_json, error_code, error_message "
            "FROM solana_trade_intents WHERE request_id = ?",
            ("request-secure",),
        ).fetchone()
    persisted = json.dumps(dict(row), ensure_ascii=False)
    assert PRIVATE_SENTINEL not in persisted
    assert PRIVATE_URL not in persisted


def test_legacy_provider_payload_is_scrubbed_when_store_opens(tmp_path):
    storage, store = _store(tmp_path)
    _create_submitting_intent(store)
    with storage._connect() as conn:
        conn.execute(
            """
            UPDATE solana_trade_intents
            SET order_json = ?, execute_json = ?, signature = ?,
                error_code = ?, error_message = ?
            WHERE request_id = ?
            """,
            (
                json.dumps({"transaction": "prepared-transaction", "router": PRIVATE_URL}),
                json.dumps({"status": "Failed", "nested": {"secret": PRIVATE_SENTINEL}}),
                PRIVATE_URL,
                PRIVATE_SENTINEL,
                PRIVATE_URL,
                "request-secure",
            ),
        )
        conn.commit()

    TradeIntentStore(storage)
    with storage._connect() as conn:
        row = conn.execute(
            "SELECT order_json, execute_json, signature, error_code, error_message "
            "FROM solana_trade_intents WHERE request_id = ?",
            ("request-secure",),
        ).fetchone()
    persisted = json.dumps(dict(row), ensure_ascii=False)
    assert PRIVATE_SENTINEL not in persisted
    assert PRIVATE_URL not in persisted


def test_execute_endpoint_selects_fields_instead_of_spreading_provider_payload():
    class AuthStore:
        def get_session(self, _token):
            return {"user_id": "user-1", "address": "wallet-1"}

    class Service:
        async def execute(self, **_kwargs):
            return {
                "status": "Success",
                "signature": "safe-signature",
                "totalInputAmount": "100",
                "totalOutputAmount": "25",
                "providerDiagnostic": PRIVATE_SENTINEL,
                "nested": {"url": PRIVATE_URL},
            }

        def intent_status(self, **_kwargs):
            return {"requestId": "request-secure", "state": "submitted"}

    app = FastAPI()
    app.include_router(build_solana_trading_router(Service(), AuthStore()))

    async def run():
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            return await client.post(
                "/trading/solana/swap/execute",
                headers={"Authorization": "Bearer token"},
                json={
                    "requestId": "request-secure",
                    "signedTransaction": "x" * 32,
                },
            )

    response = asyncio.run(run())
    assert response.status_code == 202
    assert response.json() == {
        "ok": True,
        "status": "Success",
        "signature": "safe-signature",
        "totalInputAmount": "100",
        "totalOutputAmount": "25",
        "intent": {"requestId": "request-secure", "state": "submitted"},
    }
    assert PRIVATE_SENTINEL not in response.text
    assert PRIVATE_URL not in response.text
