"""Repository transactions must release SQLite locks on every exit path."""

import sqlite3

import pytest

from hello_agents.infrastructure.database import SQLiteDatabase


def test_connection_commits_and_closes(tmp_path):
    database = SQLiteDatabase(str(tmp_path / "product.db"))
    with database.connect() as connection:
        connection.execute("CREATE TABLE lifecycle (value TEXT)")
        connection.execute("INSERT INTO lifecycle VALUES ('committed')")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    with database.connect() as reopened:
        assert (
            reopened.execute("SELECT value FROM lifecycle").fetchone()[0] == "committed"
        )


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_connection_rolls_back_and_closes_on_exception(tmp_path, error):
    database = SQLiteDatabase(str(tmp_path / "product.db"))
    with database.connect() as setup:
        setup.execute("CREATE TABLE lifecycle (value TEXT)")
    with pytest.raises(error):
        with database.connect() as connection:
            connection.execute("INSERT INTO lifecycle VALUES ('uncommitted')")
            raise error("interrupted")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
    with database.connect() as reopened:
        assert reopened.execute("SELECT COUNT(*) FROM lifecycle").fetchone()[0] == 0
        reopened.execute("INSERT INTO lifecycle VALUES ('lock released')")


def test_sqlite_pool_reuses_connections_across_checkouts(tmp_path):
    database = SQLiteDatabase(str(tmp_path / "pooled.db"), pool_size=4)
    try:
        for _ in range(25):
            with database.connect() as conn:
                assert conn.execute("SELECT 1").fetchone()[0] == 1
        stats = database.pool_stats()
        assert stats["created"] == 1
        assert stats["reused"] == 24
        assert stats["idle"] == 1
        assert stats["checked_out"] == 0
    finally:
        database.close()


def test_read_paths_do_not_perform_writes_and_indexes_exist(tmp_path):
    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.solana_trading.storage import TradeIntentStore

    storage = TradingStorage(str(tmp_path / "readonly-check.db"), migrate_json=False)
    intents = TradeIntentStore(storage)
    try:
        storage.create_price_alert(
            alert_id="alert-exp",
            user_id="user-1",
            mint="So11111111111111111111111111111111111111112",
            symbol="SOL",
            direction="below",
            threshold_usd=100.0,
            expires_at="2000-01-01T00:00:00+00:00",
        )
        intents.create(
            request_id="req-1",
            user_id="user-1",
            wallet_address="wallet-1",
            input_mint="in",
            output_mint="out",
            amount="10",
            order={"transaction": "tx"},
        )
        with storage.connect() as conn:
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                ).fetchall()
            }
            assert "idx_price_alerts_status_expires" in indexes
            assert "idx_solana_trade_state_expires" in indexes
            before_changes = conn.total_changes

        assert storage.list_price_alerts("user-1")[0]["status"] == "expired"
        assert storage.list_open_price_alerts("user-1") == []
        assert storage.list_active_price_alerts() == []
        assert intents.get_owned("req-1", "user-1", "wallet-1") is not None
        assert len(intents.list_owned("user-1", "wallet-1")) == 1
        assert intents.list_reconcilable() == []

        with storage.connect() as conn:
            assert conn.total_changes == before_changes

        assert storage.expire_due_price_alerts() == 1
    finally:
        storage.close()


def test_external_content_fts5_upgrade_and_search(tmp_path):
    from hello_agents.api.trading_storage import TradingStorage

    storage = TradingStorage(str(tmp_path / "fts.db"), migrate_json=False)
    try:
        with storage.connect() as conn:
            version = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'memory_fts5'"
            ).fetchone()["value"]
            assert version == "2"
        item = storage.upsert_memory(
            memory_id="mem-1",
            owner_id="user-1",
            namespace="trading",
            memory_type="preference",
            content="Prefer conservative Solana slippage",
            asset_symbol="SOL",
        )
        assert item["id"] == "mem-1"
        found = storage.search_memories("user-1", "conservative")
        assert [row["id"] for row in found] == ["mem-1"]
        storage.update_memory("user-1", "mem-1", content="Updated Jupiter preference")
        assert [row["id"] for row in storage.search_memories("user-1", "Jupiter")] == ["mem-1"]
        assert storage.forget_memory("user-1", "mem-1") is True
    finally:
        storage.close()


def test_sqlite_pool_discards_broken_connection_on_operational_error_and_evicts_on_disk_io_error(
    tmp_path,
):
    database = SQLiteDatabase(str(tmp_path / "recovery.db"), pool_size=4)
    try:
        with database.connect() as conn1:
            conn1.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")
            conn1.execute("INSERT INTO items VALUES (1)")
            with database.connect() as conn2:
                assert conn2.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
        assert database.pool_stats()["idle"] == 2

        # IntegrityError is an application constraint violation; connection stays healthy and reusable.
        with pytest.raises(sqlite3.IntegrityError):
            with database.connect() as conn:
                conn.execute("INSERT INTO items VALUES (1)")
        assert database.pool_stats()["idle"] == 2

        # OperationalError("disk I/O error") must discard the broken connection AND evict stale siblings.
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            with database.connect():
                raise sqlite3.OperationalError("disk I/O error")
        assert database.pool_stats()["idle"] == 0
        assert database.pool_stats()["checked_out"] == 0

        # Next checkout transparently opens a clean connection and succeeds.
        with database.connect() as fresh:
            assert fresh.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert database.pool_stats()["idle"] == 1
    finally:
        database.close()
