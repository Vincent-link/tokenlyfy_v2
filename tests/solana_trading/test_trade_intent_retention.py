from datetime import datetime, timedelta, timezone

import pytest

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.solana_trading.storage import TradeIntentStore


SIGNED_TRANSACTION = "signed-transaction-material"
WALLET_SIGNATURE = "wallet-signature-material"


@pytest.fixture
def intent_store(tmp_path):
    storage = TradingStorage(db_path=str(tmp_path / "trade-retention.db"), migrate_json=False)
    return storage, TradeIntentStore(storage)


def _create_submitting(store: TradeIntentStore, *, request_id: str) -> None:
    store.create(
        request_id=request_id,
        user_id="user-1",
        wallet_address="wallet-1",
        input_mint="input-mint",
        output_mint="output-mint",
        amount="100",
        order={"transaction": "prepared-transaction", "lastValidBlockHeight": 123},
    )
    assert store.mark_submitting(
        request_id,
        "user-1",
        "wallet-1",
        signed_transaction=SIGNED_TRANSACTION,
        wallet_signature=WALLET_SIGNATURE,
        signature_hint="chain-signature",
    )


def _raw_sensitive_material(storage: TradingStorage, request_id: str):
    with storage._connect() as conn:
        return conn.execute(
            """
            SELECT state, signed_transaction, wallet_signature, attempt_count,
                   error_code, error_message
            FROM solana_trade_intents WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()


def test_failed_intent_immediately_erases_replayable_wallet_material(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-failed")

    store.finish(
        "request-failed",
        "user-1",
        "wallet-1",
        {"status": "Failed", "signature": "chain-signature"},
        chain_failure=True,
    )

    row = _raw_sensitive_material(storage, "request-failed")
    assert row["state"] == "failed"
    assert row["signed_transaction"] is None
    assert row["wallet_signature"] is None


def test_confirmed_intent_immediately_erases_replayable_wallet_material(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-confirmed")
    store.finish(
        "request-confirmed",
        "user-1",
        "wallet-1",
        {"status": "Pending", "signature": "chain-signature"},
    )

    assert store.mark_confirmed(
        "request-confirmed",
        "user-1",
        "wallet-1",
        signature="chain-signature",
        confirmation_status="confirmed",
    )

    row = _raw_sensitive_material(storage, "request-confirmed")
    assert row["state"] == "confirmed"
    assert row["signed_transaction"] is None
    assert row["wallet_signature"] is None


@pytest.mark.parametrize("state", ["submitting", "submitted", "unknown"])
def test_recoverable_states_retain_exact_signed_material(intent_store, state):
    storage, store = intent_store
    request_id = f"request-{state}"
    _create_submitting(store, request_id=request_id)
    if state == "submitted":
        store.finish(
            request_id,
            "user-1",
            "wallet-1",
            {"status": "Pending", "signature": "chain-signature"},
        )
    elif state == "unknown":
        store.mark_unknown(request_id, "user-1", "wallet-1")

    row = _raw_sensitive_material(storage, request_id)
    assert row["state"] == state
    assert row["signed_transaction"] == SIGNED_TRANSACTION
    assert row["wallet_signature"] == WALLET_SIGNATURE


def test_expired_awaiting_signature_is_materialized_and_scrubbed(intent_store):
    storage, store = intent_store
    store.create(
        request_id="request-expired",
        user_id="user-1",
        wallet_address="wallet-1",
        input_mint="input-mint",
        output_mint="output-mint",
        amount="100",
        order={"transaction": "prepared-transaction", "lastValidBlockHeight": 123},
    )
    expired_at = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with storage._connect() as conn:
        conn.execute(
            """
            UPDATE solana_trade_intents
            SET expires_at = ?, signed_transaction = ?, wallet_signature = ?
            WHERE request_id = ?
            """,
            (expired_at, SIGNED_TRANSACTION, WALLET_SIGNATURE, "request-expired"),
        )
        conn.commit()

    intent = store.get_owned("request-expired", "user-1", "wallet-1")

    assert intent is not None
    assert intent["state"] == "expired"
    assert intent["signed_transaction"] is None
    assert intent["wallet_signature"] is None


def test_retry_exhaustion_keeps_outcome_unknown_and_scrubs_replay_material(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-retry-exhausted")
    store.mark_unknown("request-retry-exhausted", "user-1", "wallet-1")

    assert not store.mark_submission_retry(
        "request-retry-exhausted",
        "user-1",
        "wallet-1",
        max_attempts=1,
    )

    row = _raw_sensitive_material(storage, "request-retry-exhausted")
    assert row["state"] == "unknown"
    assert row["signed_transaction"] is None
    assert row["wallet_signature"] is None
    assert row["error_code"] == "execute_transport_error"
    assert store.list_reconcilable()[0]["signature"] == "chain-signature"


def test_retry_with_budget_retains_material_for_recovery(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-retryable")
    store.mark_unknown("request-retryable", "user-1", "wallet-1")

    assert store.mark_submission_retry(
        "request-retryable",
        "user-1",
        "wallet-1",
        max_attempts=2,
    )

    row = _raw_sensitive_material(storage, "request-retryable")
    assert row["state"] == "submitting"
    assert row["attempt_count"] == 2
    assert row["signed_transaction"] == SIGNED_TRANSACTION
    assert row["wallet_signature"] == WALLET_SIGNATURE


@pytest.mark.parametrize("response", [
    {"status": "Pending"},
    {"status": "Success"},
    {"status": "Failed"},
    {"status": "Success", "signature": "different-transaction"},
])
def test_provider_cannot_erase_or_replace_canonical_signature(intent_store, response):
    _, store = intent_store
    _create_submitting(store, request_id="request-provider-response")
    result = store.finish("request-provider-response", "user-1", "wallet-1", response)
    intent = store.get_owned("request-provider-response", "user-1", "wallet-1")
    assert result["signature"] == intent["signature"] == "chain-signature"
    assert intent["state"] in {"submitted", "unknown"}
    assert store.list_reconcilable()[0]["request_id"] == "request-provider-response"
    if response.get("signature"):
        assert intent["signed_transaction"] is None


def test_store_initialization_scrubs_legacy_terminal_rows(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-legacy-terminal")
    with storage._connect() as conn:
        conn.execute(
            """
            UPDATE solana_trade_intents
            SET state = 'confirmed', signed_transaction = ?, wallet_signature = ?
            WHERE request_id = ?
            """,
            (SIGNED_TRANSACTION, WALLET_SIGNATURE, "request-legacy-terminal"),
        )
        conn.commit()

    TradeIntentStore(storage)

    row = _raw_sensitive_material(storage, "request-legacy-terminal")
    assert row["state"] == "confirmed"
    assert row["signed_transaction"] is None
    assert row["wallet_signature"] is None


def test_deferred_startup_scrub_and_explicit_maintenance_scrub(intent_store):
    storage, store = intent_store
    _create_submitting(store, request_id="request-deferred-scrub")
    with storage._connect() as conn:
        conn.execute(
            """
            UPDATE solana_trade_intents
            SET state = 'confirmed', signed_transaction = ?, wallet_signature = ?
            WHERE request_id = ?
            """,
            (SIGNED_TRANSACTION, WALLET_SIGNATURE, "request-deferred-scrub"),
        )
        conn.commit()

    deferred_store = TradeIntentStore(storage, run_startup_scrub=False)
    row_before = _raw_sensitive_material(storage, "request-deferred-scrub")
    assert row_before["signed_transaction"] == SIGNED_TRANSACTION
    assert row_before["wallet_signature"] == WALLET_SIGNATURE

    deferred_store.run_maintenance_scrub()
    row_after = _raw_sensitive_material(storage, "request-deferred-scrub")
    assert row_after["signed_transaction"] is None
    assert row_after["wallet_signature"] is None
