"""Integration tests for PostgreSQL pool, Alembic migrations, and Redis distributed state."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
from typing import Any

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, insert, inspect, select, text
from sqlalchemy.schema import CreateTable

from hello_agents.api.chat_runtime import RedisSessionTurnRegistry, SessionTurnRegistry
from hello_agents.api.rate_limit import RedisSlidingWindowRateLimiter, allow_rate_limit
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.wallet_auth import WalletAuthStore
import hello_agents.infrastructure.postgres as postgres_mod
from hello_agents.infrastructure.database import (
    acquire_write_lock,
    compile_statement,
    dialect_insert,
    ensure_tables,
    table_columns,
    table_exists,
)
from hello_agents.infrastructure.tables import (
    AUTH_TABLES,
    chat_messages,
    chat_sessions,
    metadata as schema_metadata,
)
from hello_agents.solana_trading.storage import TradeIntentStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_sqlalchemy_core_tables_and_dialect_compilation(tmp_path, monkeypatch):
    assert not hasattr(postgres_mod, "translate_sql_for_postgres")
    pg_source = (REPO_ROOT / "hello_agents" / "infrastructure" / "postgres.py").read_text(
        encoding="utf-8"
    )
    assert "translate_sql_for_postgres" not in pg_source
    assert "import re" not in pg_source

    # All persistence modules must be free of legacy SQLite-specific idioms.
    scan_targets = [
        REPO_ROOT / "hello_agents" / "infrastructure" / "schema.py",
        REPO_ROOT / "hello_agents" / "api" / "wallet_auth.py",
        REPO_ROOT / "hello_agents" / "solana_trading" / "storage.py",
        *(REPO_ROOT / "hello_agents" / "infrastructure" / "repositories").glob("*.py"),
    ]
    forbidden = ("PRAGMA table_info", "INSERT OR IGNORE", "INSERT OR REPLACE", "sqlite_master", "lastrowid")
    for path in scan_targets:
        content = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, f"{token!r} still present in {path}"

    # Verify canonical MetaData table and column sets match Alembic head on SQLite.
    db_file = tmp_path / "alembic_core_check.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_file))
    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    alembic_command.upgrade(cfg, "head")

    engine = create_engine(f"sqlite:///{db_file}")
    try:
        inspector = inspect(engine)
        alembic_tables = {
            name
            for name in inspector.get_table_names()
            if name != "alembic_version" and not name.startswith("user_memories_fts")
        }
        assert set(schema_metadata.tables) == alembic_tables
        for table_name, table in schema_metadata.tables.items():
            reflected_cols = {col["name"] for col in inspector.get_columns(table_name)}
            assert set(table.columns.keys()) == reflected_cols, (
                f"Column drift in {table_name}"
            )
    finally:
        engine.dispose()

    # Verify explicit PostgreSQL vs SQLite compilation.
    from hello_agents.infrastructure.database import _PG_DIALECT, _SQLITE_DIALECT

    pg_ddl = str(CreateTable(chat_messages, if_not_exists=True).compile(dialect=_PG_DIALECT))
    sqlite_ddl = str(CreateTable(chat_messages, if_not_exists=True).compile(dialect=_SQLITE_DIALECT))
    assert "BIGSERIAL" in pg_ddl
    assert "AUTOINCREMENT" in sqlite_ddl

    pg_upsert, pg_upsert_params = compile_statement(
        dialect_insert("postgresql", chat_sessions)
        .values(
            session_id="s1",
            user_id="u1",
            title="t",
            created_at="2026-01-01",
            updated_at="2026-01-01",
        )
        .on_conflict_do_nothing(),
        "postgresql",
    )
    assert "ON CONFLICT DO NOTHING" in pg_upsert
    assert "%(session_id)s" in pg_upsert and pg_upsert_params["session_id"] == "s1"

    sqlite_upsert, sqlite_upsert_params = compile_statement(
        dialect_insert("sqlite", chat_sessions)
        .values(
            session_id="s1",
            user_id="u1",
            title="t",
            created_at="2026-01-01",
            updated_at="2026-01-01",
        )
        .on_conflict_do_nothing(),
        "sqlite",
    )
    assert "ON CONFLICT DO NOTHING" in sqlite_upsert
    assert sqlite_upsert_params[0] == "s1"

    ret_pg, _ = compile_statement(
        insert(chat_messages)
        .values(session_id="s1", role="user", content="why?", created_at="2026-01-01")
        .returning(chat_messages.c.id),
        "postgresql",
    )
    assert "RETURNING chat_messages.id" in ret_pg
    assert "?" not in ret_pg

    sel_pg, sel_pg_params = compile_statement(
        select(chat_sessions).where(chat_sessions.c.title == "why?"),
        "postgresql",
    )
    assert "%(title_1)s" in sel_pg and sel_pg_params["title_1"] == "why?"

    sel_sqlite, sel_sqlite_params = compile_statement(
        select(chat_sessions).where(chat_sessions.c.title == "why?"),
        "sqlite",
    )
    assert "?" in sel_sqlite and sel_sqlite_params == ("why?",)

    in_stmt = select(chat_sessions.c.session_id).where(
        chat_sessions.c.session_id.in_(["a", "b"])
    )
    in_sqlite, in_sqlite_params = compile_statement(in_stmt, "sqlite")
    assert "POSTCOMPILE" not in in_sqlite and in_sqlite_params == ("a", "b")
    in_pg, in_pg_params = compile_statement(in_stmt, "postgresql")
    assert "POSTCOMPILE" not in in_pg
    assert set(in_pg_params.values()) == {"a", "b"}

    empty_in_stmt = select(chat_sessions.c.session_id).where(
        chat_sessions.c.session_id.in_([])
    )
    empty_sqlite, empty_sqlite_params = compile_statement(empty_in_stmt, "sqlite")
    assert "POSTCOMPILE" not in empty_sqlite and empty_sqlite_params == ()
    empty_pg, empty_pg_params = compile_statement(empty_in_stmt, "postgresql")
    assert "POSTCOMPILE" not in empty_pg and empty_pg_params == {}


def test_postgres_connection_proxy_executes_compiled_core_without_qmarks():
    class _FakeDesc:
        def __init__(self, name: str) -> None:
            self.name = name

    class _FakeCursor:
        def __init__(self, log: list[tuple[str, Any]]) -> None:
            self._log = log
            self.description = [_FakeDesc("id")]
            self.rowcount = 1
            self._rows: list[tuple[Any, ...]] = []

        def execute(self, sql: str, params: Any = None) -> None:
            self._log.append((sql, params))
            if "information_schema.columns" in sql:
                self.description = [_FakeDesc("name")]
                self._rows = [("token",), ("last_seen_at",)]
            elif "information_schema.tables" in sql:
                self.description = [_FakeDesc("?column?")]
                self._rows = [(1,)]
            elif "RETURNING" in sql:
                self.description = [_FakeDesc("id")]
                self._rows = [(42,)]
            elif "SELECT %(x)s AS x" in sql:
                self.description = [_FakeDesc("x")]
                self._rows = [(1,)]
            else:
                self._rows = []

        def executemany(self, sql: str, seq: Any) -> None:
            self._log.append((sql, list(seq)))

        def fetchone(self) -> Any:
            if not self._rows:
                return None
            return postgres_mod._hybrid_row_factory(self)(self._rows[0])

        def fetchall(self) -> list[Any]:
            factory = postgres_mod._hybrid_row_factory(self)
            return [factory(row) for row in self._rows]

        def close(self) -> None:
            pass

    class _FakePsycopgConn:
        def __init__(self) -> None:
            self.executed: list[tuple[str, Any]] = []

        def cursor(self, row_factory: Any = None) -> _FakeCursor:
            return _FakeCursor(self.executed)

        def commit(self) -> None:
            pass

        def rollback(self) -> None:
            pass

        def close(self) -> None:
            pass

    raw = _FakePsycopgConn()
    proxy = postgres_mod._PostgresConnectionProxy(raw, owns_connection=False)

    ensure_tables(proxy, AUTH_TABLES)
    acquire_write_lock(proxy, "schema:init")
    assert table_exists(proxy, "wallet_auth_sessions") is True
    assert table_columns(proxy, "wallet_auth_sessions") == {"token", "last_seen_at"}
    proxy.execute(
        dialect_insert(proxy, chat_sessions)
        .values(
            session_id="s1",
            user_id="u1",
            title=None,
            created_at="2026-01-01",
            updated_at="2026-01-01",
        )
        .on_conflict_do_nothing()
    )
    msg_row = proxy.execute(
        insert(chat_messages)
        .values(
            session_id="s1",
            role="user",
            content="hi",
            meta=None,
            created_at="2026-01-01",
        )
        .returning(chat_messages.c.id)
    ).fetchone()
    assert msg_row is not None and msg_row["id"] == 42

    literal_row = proxy.execute(
        text("SELECT :x AS x WHERE 'why?' = 'why?'"),
        {"x": 1},
    ).fetchone()
    assert literal_row is not None and literal_row["x"] == 1

    for sql_text, _params in raw.executed:
        stripped = sql_text.replace("'why?'", "")
        assert "?" not in stripped, f"Unexpected qmark in PG query: {sql_text}"
    sql_joined = "\n".join(sql for sql, _ in raw.executed)
    assert "pg_advisory_xact_lock" in sql_joined
    assert "information_schema.tables" in sql_joined
    assert "information_schema.columns" in sql_joined
    assert "ON CONFLICT DO NOTHING" in sql_joined
    assert "RETURNING chat_messages.id" in sql_joined


def test_alembic_upgrade_and_downgrade_on_sqlite(tmp_path, monkeypatch):
    db_file = tmp_path / "alembic_sqlite.db"
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_file))
    cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))

    alembic_command.upgrade(cfg, "head")
    storage = TradingStorage(str(db_file), migrate_json=False)
    try:
        storage.update_profile("user-alembic", notes="ok")
        assert storage.get_profile("user-alembic").notes == "ok"
    finally:
        storage.close()

    alembic_command.downgrade(cfg, "base")
    alembic_command.upgrade(cfg, "head")


@pytest.mark.skipif(
    not (shutil.which("initdb") and shutil.which("pg_ctl") and shutil.which("createdb")),
    reason="local PostgreSQL binaries not available",
)
def test_live_postgresql_alembic_and_full_storage_roundtrip(tmp_path, monkeypatch):
    import tempfile

    pgdata = tmp_path / "pgdata"
    pgsock = Path(tempfile.mkdtemp(prefix="noapg_", dir="/tmp"))
    port = _free_port()
    env = dict(os.environ)
    env["LC_ALL"] = "C"

    subprocess.run(
        ["initdb", "-D", str(pgdata), "-A", "trust", "-U", "postgres", "--encoding=UTF8"],
        check=True,
        capture_output=True,
        env=env,
    )
    start_proc = subprocess.run(
        [
            "pg_ctl",
            "-D",
            str(pgdata),
            "-o",
            f"-k {pgsock} -h 127.0.0.1 -p {port}",
            "-l",
            str(tmp_path / "pg.log"),
            "start",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if start_proc.returncode != 0:
        log_text = (tmp_path / "pg.log").read_text(encoding="utf-8", errors="ignore") if (tmp_path / "pg.log").exists() else ""
        pytest.fail(f"pg_ctl start failed: {start_proc.stderr}\n{log_text}")
    try:
        subprocess.run(
            ["createdb", "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "noa_test"],
            check=True,
            capture_output=True,
            env=env,
        )
        dsn = f"postgresql://postgres@127.0.0.1:{port}/noa_test"
        monkeypatch.setenv("DATABASE_URL", dsn)

        cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
        alembic_command.upgrade(cfg, "head")

        storage = TradingStorage(migrate_json=False)
        try:
            assert storage.database.dialect == "postgresql"

            # Profiles + upsert
            storage.update_profile("pg-user-1", notes="first")
            storage.update_profile("pg-user-1", notes="second")
            profile = storage.get_profile("pg-user-1")
            assert profile is not None and profile.notes == "second"

            # Sessions + messages returning BIGSERIAL id
            storage.create_session("pg-sess-1", "pg-user-1", title="PG Test")
            ids = storage.append_messages(
                "pg-sess-1",
                [("user", "check SOL", None), ("assistant", "SOL ok", '{"k": 1}')],
            )
            assert len(ids) == 2 and ids[1] > ids[0]
            assert storage.get_message("pg-sess-1", ids[0])["content"] == "check SOL"

            # Memories + native PostgreSQL tsvector GIN search (OR semantics)
            storage.upsert_memory(
                memory_id="pg-mem-1",
                owner_id="pg-user-1",
                namespace="trading",
                memory_type="preference",
                content="Always keep conservative slippage on Jupiter",
                asset_symbol="SOL",
            )
            hits = storage.search_memories("pg-user-1", "conservative Jupiter")
            assert [row["id"] for row in hits] == ["pg-mem-1"]
            or_hits = storage.search_memories("pg-user-1", "conservative nonexistent_token")
            assert [row["id"] for row in or_hits] == ["pg-mem-1"]
            # Wildcard characters must not wipe memories; ILIKE matches case-insensitively on PG.
            assert storage.forget_memories("pg-user-1", query="%") == 0
            assert storage.forget_memories("pg-user-1", query="_") == 0
            assert storage.forget_memories("pg-user-1", query="sol") == 1

            # Cursor iteration + PG advisory xact lock on session helpers & negative limit clamping
            assert storage.append_trade_status_once(
                "pg-sess-1",
                "Swap submitted",
                {"request_id": "pg-req-1", "status": "pending"},
            ) is True
            assert storage.append_trade_status_once(
                "pg-sess-1",
                "Swap submitted",
                {"request_id": "pg-req-1", "status": "pending"},
            ) is False
            follow_up_1 = storage.append_post_swap_follow_up_once(
                "pg-sess-1", "pg-req-1", "Done", [{"label": "Check"}]
            )
            follow_up_2 = storage.append_post_swap_follow_up_once(
                "pg-sess-1", "pg-req-1", "Done", [{"label": "Check"}]
            )
            assert follow_up_1["id"] == follow_up_2["id"]
            assert len(storage.list_sessions("pg-user-1", limit=-5)) == 1

            # Wallet activity ledger (JSONB fee_evidence_version, WHEN ? = 1, history_complete)
            wallet_addr = "WalletPg11111111111111111111111111111111"
            storage.upsert_wallet_activities(
                user_id="pg-user-1",
                wallet_address=wallet_addr,
                activities=[
                    {
                        "signature": "pg-sig-1",
                        "block_time": 1_700_000_000,
                        "enrichment_status": "enriched",
                        "fee_evidence_version": 2,
                    }
                ],
            )
            storage.upsert_wallet_activities(
                user_id="pg-user-1",
                wallet_address=wallet_addr,
                activities=[
                    {
                        "signature": "pg-sig-1",
                        "block_time": 1_700_000_000,
                        "enrichment_status": "enriched",
                        "fee_evidence_version": 1,
                    }
                ],
            )
            activities = storage.list_wallet_activities(
                user_id="pg-user-1", wallet_address=wallet_addr
            )
            assert activities[0]["fee_evidence_version"] == 2
            sync_state = storage.update_wallet_activity_sync(
                user_id="pg-user-1",
                wallet_address=wallet_addr,
                newest_signature="pg-sig-1",
                oldest_signature="pg-sig-1",
                oldest_block_time=1_700_000_000,
                history_complete=True,
                advance_oldest=True,
            )
            assert sync_state["history_complete"] is True
            sync_state_2 = storage.update_wallet_activity_sync(
                user_id="pg-user-1",
                wallet_address=wallet_addr,
                newest_signature="pg-sig-1",
                oldest_signature="pg-sig-0",
                oldest_block_time=1_699_999_000,
                history_complete=False,
                advance_oldest=True,
            )
            assert sync_state_2["history_complete"] is True
            assert sync_state_2["oldest_signature"] == "pg-sig-0"

            # Direct open_connection() context manager and explicit close()
            with storage._connect() as raw_conn:
                assert raw_conn.execute("SELECT 1").fetchone()[0] == 1
            manual_conn = storage._connect()
            try:
                assert manual_conn.execute("SELECT 1").fetchone()[0] == 1
            finally:
                manual_conn.close()

            # Price alerts
            storage.create_price_alert(
                alert_id="pg-alert-1",
                user_id="pg-user-1",
                mint="So11111111111111111111111111111111111111112",
                symbol="SOL",
                direction="below",
                threshold_usd=100.0,
            )
            assert len(storage.list_active_price_alerts()) == 1

            # Wallet auth sessions + TradeIntentStore (including finish() with None and str signature)
            auth_store = WalletAuthStore(storage, allowed_origins=["http://localhost:5173"])
            session = auth_store.create_session("pg-user-1", wallet_addr)
            assert auth_store.get_session(session["auth_token"])["user_id"] == "pg-user-1"

            intents = TradeIntentStore(storage)
            intents.create(
                request_id="pg-req-1",
                user_id="pg-user-1",
                wallet_address=wallet_addr,
                input_mint="in",
                output_mint="out",
                amount="1000",
                order={"transaction": "tx-b64"},
            )
            with pytest.raises(ValueError, match="已存在"):
                intents.create(
                    request_id="pg-req-1",
                    user_id="pg-user-1",
                    wallet_address=wallet_addr,
                    input_mint="in",
                    output_mint="out",
                    amount="1000",
                    order={"transaction": "tx-b64"},
                )
            assert intents.get_owned("pg-req-1", "pg-user-1", wallet_addr)["state"] == "awaiting_signature"
            assert intents.mark_executing("pg-req-1", "pg-user-1", wallet_addr) is True
            # finish() with None signature must not raise PG IndeterminateDatatype
            res_unknown = intents.finish(
                "pg-req-1", "pg-user-1", wallet_addr, {"status": "Unknown"}
            )
            assert res_unknown["status"] == "Unknown"
            # finish() with valid signature must record submitted_at cleanly
            res_sub = intents.finish(
                "pg-req-1",
                "pg-user-1",
                wallet_addr,
                {"status": "Success", "signature": "5" * 87},
            )
            assert res_sub["signature"] == "5" * 87
            finished_row = intents.get_owned("pg-req-1", "pg-user-1", wallet_addr)
            assert finished_row["state"] == "submitted"
            assert finished_row["submitted_at"] is not None

            # Second storage boot with SKIP_RUNTIME_SCHEMA_INIT=1 skips DDL cleanly
            monkeypatch.setenv("SKIP_RUNTIME_SCHEMA_INIT", "1")
            storage2 = TradingStorage(migrate_json=False)
            try:
                assert storage2.get_profile("pg-user-1").notes == "second"
            finally:
                storage2.close()

            stats = storage.database.pool_stats()
            assert stats["pool_size"] >= 2
        finally:
            storage.close()
    finally:
        subprocess.run(
            ["pg_ctl", "-D", str(pgdata), "-m", "immediate", "stop"],
            capture_output=True,
            env=env,
        )
        shutil.rmtree(pgsock, ignore_errors=True)


@pytest.mark.skipif(
    not shutil.which("redis-server"),
    reason="local redis-server binary not available",
)
def test_live_redis_async_rate_limiter_and_distributed_turn_registry(tmp_path):
    port = _free_port()
    proc = subprocess.Popen(
        [
            "redis-server",
            "--port",
            str(port),
            "--save",
            "",
            "--appendonly",
            "no",
            "--dir",
            str(tmp_path),
            "--maxmemory",
            "32mb",
            "--maxmemory-policy",
            "volatile-lru",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    redis_url = f"redis://127.0.0.1:{port}/0"
    try:
        # Wait briefly for Redis to accept connections.
        limiter = None
        for _ in range(30):
            try:
                limiter = RedisSlidingWindowRateLimiter(redis_url)
                break
            except Exception:
                time.sleep(0.05)
        assert limiter is not None

        async def _verify_async_limiter() -> None:
            assert await limiter.ping_async() is True
            assert await allow_rate_limit(limiter, "u1", limit=2, window_seconds=30) is True
            assert await allow_rate_limit(limiter, "u1", limit=2, window_seconds=30) is True
            assert await allow_rate_limit(limiter, "u1", limit=2, window_seconds=30) is False
            await limiter.aclose()

        asyncio.run(_verify_async_limiter())

        # Distributed turn lock across two independent worker instances
        reg_a = RedisSessionTurnRegistry(redis_url, ttl_seconds=30)
        reg_b = RedisSessionTurnRegistry(redis_url, ttl_seconds=30)
        try:
            tok1 = reg_a.acquire("sess-distributed")
            assert tok1 is not None
            assert reg_b.acquire("sess-distributed") is None
            # Wrong token cannot release
            reg_b.release("sess-distributed", "wrong-token")
            assert reg_b.acquire("sess-distributed") is None
            # Correct token releases across workers
            reg_a.release("sess-distributed", tok1)
            tok2 = reg_b.acquire("sess-distributed")
            assert tok2 is not None
            reg_b.release("sess-distributed", tok2)
        finally:
            asyncio.run(reg_a.aclose())
            asyncio.run(reg_b.aclose())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
