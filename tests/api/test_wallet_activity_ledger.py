from hello_agents.api.trading_storage import TradingStorage


def _activity(signature: str, block_time: int | None) -> dict:
    return {
        "id": signature,
        "signature": signature,
        "block_time": block_time,
        "status": "Success",
        "type": "Transaction",
        "asset_deltas": [],
    }


def test_wallet_activity_ledger_is_durable_and_paginated(tmp_path):
    storage = TradingStorage(str(tmp_path / "ledger.db"), migrate_json=False)
    activities = [_activity(f"sig-{index}", 100 + index) for index in range(5)]
    assert storage.upsert_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        activities=activities,
    ) == 5
    state = storage.update_wallet_activity_sync(
        user_id="user-1",
        wallet_address="wallet-1",
        newest_signature="sig-4",
        oldest_signature="sig-0",
        oldest_block_time=100,
        history_complete=True,
    )
    assert state["synced_count"] == 5
    assert state["history_complete"] is True
    page = storage.list_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        limit=2,
        offset=2,
    )
    assert [row["signature"] for row in page] == ["sig-2", "sig-1"]


def test_signature_only_refresh_does_not_erase_enriched_activity(tmp_path):
    storage = TradingStorage(str(tmp_path / "enrichment.db"), migrate_json=False)
    enriched = _activity("sig-1", 100)
    enriched["asset_deltas"] = [{"mint": "mint-1", "symbol": "TEST", "amount": "1"}]
    storage.upsert_wallet_activities(
        user_id="user-1", wallet_address="wallet-1", activities=[enriched]
    )
    storage.upsert_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        activities=[_activity("sig-1", 100)],
    )
    row = storage.list_wallet_activities(
        user_id="user-1", wallet_address="wallet-1", limit=1
    )[0]
    assert row["asset_deltas"][0]["symbol"] == "TEST"


def test_signature_only_refresh_preserves_failed_transaction_fee_evidence(tmp_path):
    storage = TradingStorage(str(tmp_path / "failed-fee.db"), migrate_json=False)
    paid_fee = {
        **_activity("sig-failed", 100), "status": "Failed", "err": True,
        "fee_lamports": 5_000, "wallet_fee_lamports": 5_000,
        "fee_payer": "wallet-1", "fee_evidence_version": 1,
    }
    storage.upsert_wallet_activities(user_id="user-1", wallet_address="wallet-1", activities=[paid_fee])
    storage.upsert_wallet_activities(user_id="user-1", wallet_address="wallet-1", activities=[{
        **_activity("sig-failed", 100), "fee_lamports": None, "wallet_fee_lamports": None,
        "fee_payer": None, "fee_evidence_version": None,
    }])
    row = storage.list_wallet_activities(user_id="user-1", wallet_address="wallet-1", limit=1)[0]
    assert row == paid_fee


def test_fee_reparse_upgrades_legacy_deltas_and_cannot_be_replaced_by_old_parser(tmp_path):
    storage = TradingStorage(str(tmp_path / "reparsed-fee.db"), migrate_json=False)
    old = {
        **_activity("sig-1", 100), "fee_lamports": 5_000,
        "asset_deltas": [{"mint": "sol", "symbol": "SOL", "amount": "0.099995"}],
    }
    reparsed = {
        **old, "fee_evidence_version": 1, "fee_payer": "wallet-1", "wallet_fee_lamports": 5_000,
        "asset_deltas": [{"mint": "sol", "symbol": "SOL", "amount": "0.1"}],
    }
    for activity in [old, reparsed, old]:
        storage.upsert_wallet_activities(user_id="user-1", wallet_address="wallet-1", activities=[activity])
    row = storage.list_wallet_activities(user_id="user-1", wallet_address="wallet-1", limit=1)[0]
    assert row == reparsed


def test_unknown_fee_remains_null_after_storage_round_trip(tmp_path):
    storage = TradingStorage(str(tmp_path / "unknown-fee.db"), migrate_json=False)
    activity = {
        **_activity("sig-1", 100), "fee_lamports": None, "wallet_fee_lamports": None,
        "fee_payer": "sponsor", "fee_evidence_version": 1,
    }
    storage.upsert_wallet_activities(user_id="user-1", wallet_address="wallet-1", activities=[activity])
    assert storage.list_wallet_activities(user_id="user-1", wallet_address="wallet-1", limit=1)[0] == activity


def test_analytics_can_read_the_entire_persisted_ledger(tmp_path):
    storage = TradingStorage(str(tmp_path / "complete-ledger.db"), migrate_json=False)
    storage.upsert_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        activities=[_activity(f"sig-{index}", index) for index in range(520)],
    )

    page = storage.list_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        limit=50,
    )
    complete_ledger = storage.list_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        limit=None,
    )

    assert len(page) == 50
    assert len(complete_ledger) == 520


def test_backfill_cursor_advances_when_rpc_block_time_is_missing(tmp_path):
    storage = TradingStorage(str(tmp_path / "cursor.db"), migrate_json=False)
    storage.upsert_wallet_activities(
        user_id="user-1",
        wallet_address="wallet-1",
        activities=[_activity("sig-new", 200)],
    )
    storage.update_wallet_activity_sync(
        user_id="user-1",
        wallet_address="wallet-1",
        newest_signature="sig-new",
        oldest_signature="sig-new",
        oldest_block_time=200,
        history_complete=False,
    )

    state = storage.update_wallet_activity_sync(
        user_id="user-1",
        wallet_address="wallet-1",
        newest_signature=None,
        oldest_signature="sig-older-without-time",
        oldest_block_time=None,
        history_complete=False,
        advance_oldest=True,
    )

    assert state["oldest_signature"] == "sig-older-without-time"
    assert state["oldest_block_time"] == 200
