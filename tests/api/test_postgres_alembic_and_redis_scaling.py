"""Integration tests for PostgreSQL pool, Alembic migrations, and Redis distributed state."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest

from hello_agents.api.chat_runtime import RedisSessionTurnRegistry, SessionTurnRegistry
from hello_agents.api.rate_limit import RedisSlidingWindowRateLimiter, allow_rate_limit
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.wallet_auth import WalletAuthStore
from hello_agents.infrastructure.postgres import translate_sql_for_postgres
from hello_agents.solana_trading.storage import TradeIntentStore

REPO_ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_sql_translator_for_postgres():
    sql, cap = translate_sql_for_postgres("BEGIN IMMEDIATE")
    assert sql is None and cap is False

    sql, cap = translate_sql_for_postgres(
        "INSERT INTO chat_messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
        has_params=True,
    )
    assert sql is not None and "%s" in sql and sql.endswith("RETURNING id") and cap is True

    sql, cap = translate_sql_for_postgres(
        "INSERT OR IGNORE INTO chat_sessions (session_id, user_id) VALUES (?, ?)",
        has_params=True,
    )
    assert sql is not None and "ON CONFLICT DO NOTHING" in sql and cap is False

    sql, cap = translate_sql_for_postgres(
        "SELECT * FROM t WHERE note = 'why?' AND id = ?",
        has_params=True,
    )
    assert sql == "SELECT * FROM t WHERE note = 'why?' AND id = %s"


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

            # Memories + native PostgreSQL tsvector GIN search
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

            # Wallet auth sessions + TradeIntentStore
            auth_store = WalletAuthStore(storage, allowed_origins=["http://localhost:5173"])
            session = auth_store.create_session("pg-user-1", "WalletPg11111111111111111111111111111111")
            assert auth_store.get_session(session["auth_token"])["user_id"] == "pg-user-1"

            intents = TradeIntentStore(storage)
            intents.create(
                request_id="pg-req-1",
                user_id="pg-user-1",
                wallet_address="WalletPg11111111111111111111111111111111",
                input_mint="in",
                output_mint="out",
                amount="1000",
                order={"transaction": "tx-b64"},
            )
            with pytest.raises(ValueError, match="已存在"):
                intents.create(
                    request_id="pg-req-1",
                    user_id="pg-user-1",
                    wallet_address="WalletPg11111111111111111111111111111111",
                    input_mint="in",
                    output_mint="out",
                    amount="1000",
                    order={"transaction": "tx-b64"},
                )
            assert intents.get_owned(
                "pg-req-1", "pg-user-1", "WalletPg11111111111111111111111111111111"
            )["state"] == "awaiting_signature"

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
