from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from hello_agents.api.worker import reconcile_pending_trades, trade_recovery_enabled


SWITCHES = (
    "SOLANA_TRADING_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)


class _IntentRows:
    def __init__(self, rows):
        self.rows = rows
        self.list_calls = 0

    def list_reconcilable(self, *, limit):
        self.list_calls += 1
        return self.rows[:limit]


class _RecoveryService:
    def __init__(self, rows, *, after_first=None):
        self.intents = _IntentRows(rows)
        self.recovered = []
        self.queried = []
        self._after_first = after_first

    async def recover_submission(self, *, user_id, wallet_address, request_id):
        self.recovered.append((user_id, wallet_address, request_id))
        if len(self.recovered) == 1 and self._after_first:
            self._after_first()

    async def reconcile_intent(self, *, user_id, wallet_address, request_id):
        self.queried.append((user_id, wallet_address, request_id))


class _FailingRecoveryService(_RecoveryService):
    async def recover_submission(self, *, user_id, wallet_address, request_id):
        raise RuntimeError(
            "provider request failed "
            "https://rpc.invalid/private-key?token=must-not-log"
        )


def _intent(request_id: str) -> dict[str, str]:
    return {
        "user_id": "user-1",
        "wallet_address": "wallet-1",
        "request_id": request_id,
    }


@pytest.mark.parametrize("closed_switch", SWITCHES)
def test_worker_never_scans_or_replays_when_recovery_switch_is_closed(
    monkeypatch, closed_switch
):
    monkeypatch.setenv("APP_ENV", "development")
    for name in SWITCHES:
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv(closed_switch, "0")
    service = _RecoveryService([_intent("request-1")])

    assert trade_recovery_enabled() is False
    expected = 0 if closed_switch == "SOLANA_RECONCILE_ENABLED" else 1
    assert asyncio.run(reconcile_pending_trades(service)) == expected
    assert service.intents.list_calls == expected
    assert len(service.queried) == expected
    assert service.recovered == []


def test_worker_production_configuration_fails_closed_when_switches_are_missing(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)
    service = _RecoveryService([_intent("request-1")])

    assert trade_recovery_enabled() is False
    assert asyncio.run(reconcile_pending_trades(service)) == 0
    assert service.intents.list_calls == 0
    assert service.recovered == []


def test_worker_development_also_fails_closed_when_switches_are_missing(monkeypatch):
    from hello_agents.api import worker as worker_module

    monkeypatch.setenv("APP_ENV", "development")
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)
    assert worker_module._recovery_switch_enabled("SOLANA_SUBMIT_ENABLED") is False
    assert trade_recovery_enabled() is False

    monkeypatch.delenv("WORKER_HEARTBEAT_PATH", raising=False)
    monkeypatch.delenv("USER_PROFILE_DB_PATH", raising=False)
    hb_path = worker_module.worker_heartbeat_path()
    assert not str(hb_path).startswith("/tmp/")


def test_worker_rechecks_switches_before_each_replay(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    for name in SWITCHES:
        monkeypatch.setenv(name, "1")

    service = _RecoveryService(
        [_intent("request-1"), _intent("request-2")],
        after_first=lambda: monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0"),
    )

    assert asyncio.run(reconcile_pending_trades(service)) == 2
    assert service.intents.list_calls == 1
    assert service.recovered == [("user-1", "wallet-1", "request-1")]
    assert service.queried == [("user-1", "wallet-1", "request-2")]


def test_worker_failure_log_does_not_echo_provider_details(monkeypatch, caplog):
    monkeypatch.setenv("APP_ENV", "production")
    for name in SWITCHES:
        monkeypatch.setenv(name, "1")
    service = _FailingRecoveryService([_intent("request-1")])

    with caplog.at_level(logging.INFO, logger="hello_agents.api.worker"):
        assert asyncio.run(reconcile_pending_trades(service)) == 0

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "exception_type=RuntimeError" in messages
    assert "private-key" not in messages
    assert "must-not-log" not in messages


def test_worker_respects_explicit_pipeline_v2_disable_and_store_supports_unhalt(
    monkeypatch, tmp_path
):
    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.solana_trading import TradeIntentStore

    monkeypatch.setenv("APP_ENV", "production")
    for name in SWITCHES:
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("SOLANA_TRADE_PIPELINE_V2", "0")
    assert trade_recovery_enabled() is False

    store = TradeIntentStore(TradingStorage(str(tmp_path / "halts.db"), migrate_json=False))
    store.halt_wallet("wallet-1", "req-1")
    assert store.wallet_halted("wallet-1") is True
    assert len(store.list_halted_wallets()) == 1
    assert store.unhalt_wallet("wallet-1") is True
    assert store.wallet_halted("wallet-1") is False
    assert store.unhalt_wallet("wallet-1") is False


def test_worker_heartbeat_healthcheck(tmp_path, monkeypatch):
    import time
    from hello_agents.api import worker as worker_module

    heartbeat = tmp_path / "worker-heartbeat"
    monkeypatch.setenv("WORKER_HEARTBEAT_PATH", str(heartbeat))
    assert worker_module.check_worker_heartbeat(max_age_seconds=30) is False

    worker_module.touch_worker_heartbeat()
    assert worker_module.check_worker_heartbeat(max_age_seconds=30) is True

    heartbeat.write_text(f"{time.time() - 120:.3f}\n", encoding="utf-8")
    assert worker_module.check_worker_heartbeat(max_age_seconds=30) is False


def test_worker_production_startup_excludes_web_and_llm_vars_and_forwards_ttl(
    tmp_path: Path, monkeypatch
):
    from hello_agents.api import worker as worker_module
    import hello_agents.solana_trading.rust_accelerator as rust_accelerator_module

    monkeypatch.setattr(rust_accelerator_module, "NATIVE_RUST_AVAILABLE", True)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "worker.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("SOLANA_RPC_URL", "https://tenant.rpc.example.test/rpc")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    monkeypatch.setenv("SOLANA_TRADE_PIPELINE_V2", "0")
    monkeypatch.setenv("SOLANA_PREPARE_ENABLED", "0")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("SOLANA_ORDER_TTL_SECONDS", "240")
    for web_or_llm in (
        "WALLET_AUTH_ALLOWED_ORIGINS",
        "TRADING_CORS_ORIGINS",
        "TRUSTED_HOSTS",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(web_or_llm, raising=False)

    captured_ttls: list[int] = []
    real_intent_store = worker_module.TradeIntentStore

    def fake_intent_store(storage, *, ttl_seconds=120, run_startup_scrub=True):
        captured_ttls.append(ttl_seconds)
        return real_intent_store(
            storage, ttl_seconds=ttl_seconds, run_startup_scrub=run_startup_scrub
        )

    async def immediate_loop(_service, stop_event, *, storage=None):
        stop_event.set()

    monkeypatch.setattr(worker_module, "TradeIntentStore", fake_intent_store)
    monkeypatch.setattr(worker_module, "run_reconciliation_loop", immediate_loop)

    asyncio.run(worker_module.run_worker())
    assert captured_ttls == [240]
    assert (tmp_path / "worker-heartbeat").is_file()


def test_worker_heartbeat_falls_back_to_tmp_in_read_only_root(monkeypatch):
    from hello_agents.api import worker as worker_module

    monkeypatch.delenv("WORKER_HEARTBEAT_PATH", raising=False)
    monkeypatch.setenv("USER_PROFILE_DB_PATH", "/app/memory_data/user_profiles.db")
    monkeypatch.setattr(worker_module, "_can_write_under", lambda _p: False)

    assert str(worker_module.worker_heartbeat_path()) == "/tmp/noa-worker-heartbeat"


def test_worker_leader_lease_pg_contend_acquire_and_release():
    from hello_agents.api.worker import _WORKER_LEADER_LOCK_ID, _WorkerLeaderLease

    state = {"locked": False, "closed": 0, "queries": []}

    class FakeCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConn:
        def execute(self, sql):
            state["queries"].append(sql)
            if "pg_try_advisory_lock" in sql:
                if not state["locked"]:
                    state["locked"] = True
                    return FakeCursor((True,))
                return FakeCursor((False,))
            if "pg_advisory_unlock" in sql:
                state["locked"] = False
                return FakeCursor((True,))
            return FakeCursor(None)

        def close(self):
            state["closed"] += 1

    class FakePGDatabase:
        dialect = "postgresql"

        def open_connection(self):
            return FakeConn()

    db = FakePGDatabase()
    lease1 = _WorkerLeaderLease(db)
    lease2 = _WorkerLeaderLease(db)
    assert lease1.try_acquire() is True
    assert lease2.try_acquire() is False
    assert state["closed"] == 1
    assert any(str(_WORKER_LEADER_LOCK_ID) in q for q in state["queries"])

    lease1.release()
    assert state["locked"] is False
    assert state["closed"] == 2
    assert lease2.try_acquire() is True
    lease2.release()


def test_run_worker_standby_retries_leader_lease_then_acquires_and_releases(tmp_path, monkeypatch):
    from hello_agents.api import worker as worker_module

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "worker.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("WORKER_LEADER_RETRY_SECONDS", "0.05")

    events: list[str] = []

    class FakeLease:
        def __init__(self, _db=None, **_kwargs):
            self.attempts = 0

        def try_acquire(self):
            self.attempts += 1
            events.append(f"try:{self.attempts}")
            return self.attempts >= 2

        def release(self):
            events.append("release")

    async def immediate_loop(_service, stop_event, *, storage=None):
        events.append("loop")
        stop_event.set()

    monkeypatch.setattr(worker_module, "_WorkerLeaderLease", FakeLease)
    monkeypatch.setattr(worker_module, "run_reconciliation_loop", immediate_loop)

    asyncio.run(worker_module.run_worker())
    assert events == ["try:1", "try:2", "loop", "release"]
    assert (tmp_path / "worker-heartbeat").is_file()


def test_worker_leader_lease_sqlite_explicit_lockfile_contention(tmp_path):
    from hello_agents.api.worker import _WorkerLeaderLease

    lock_path = str(tmp_path / "worker.leader.lock")
    lease1 = _WorkerLeaderLease(None, lock_path=lock_path)
    lease2 = _WorkerLeaderLease(None, lock_path=lock_path)
    try:
        assert lease1.try_acquire() is True
        assert lease2.try_acquire() is False
        lease1.release()
        assert lease2.try_acquire() is True
    finally:
        lease1.release()
        lease2.release()


def test_create_app_skips_startup_scrub_and_worker_runs_scrub_after_leadership(
    tmp_path: Path, monkeypatch
):
    import importlib
    from hello_agents.api import worker as worker_module
    from hello_agents.solana_trading.storage import TradeIntentStore

    db_path = tmp_path / "app-worker-scrub.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RECONCILE_ENABLED", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("WORKER_LEADER_RETRY_SECONDS", "0.05")

    events: list[str] = []
    scrub_flags: list[bool] = []
    orig_scrub = TradeIntentStore._scrub_terminal_sensitive_material
    orig_init = TradeIntentStore.__init__

    def spy_init(self, storage, *, ttl_seconds=120, submitting_lease_seconds=None, run_startup_scrub=True):
        scrub_flags.append(run_startup_scrub)
        return orig_init(
            self,
            storage,
            ttl_seconds=ttl_seconds,
            submitting_lease_seconds=submitting_lease_seconds,
            run_startup_scrub=run_startup_scrub,
        )

    def spy_terminal_scrub(conn):
        events.append("scrub")
        return orig_scrub(conn)

    monkeypatch.setattr(TradeIntentStore, "__init__", spy_init)
    monkeypatch.setattr(
        TradeIntentStore, "_scrub_terminal_sensitive_material", staticmethod(spy_terminal_scrub)
    )

    app_module = importlib.import_module("hello_agents.api.app")
    import hello_agents.api.configuration as config_mod

    monkeypatch.setattr(config_mod, "_probe_llm_api_key", lambda: None)
    app_module.create_app()
    assert scrub_flags == [False]
    assert events == []

    class FakeLease:
        def __init__(self, _db=None, **_kwargs):
            self.attempts = 0

        def try_acquire(self):
            self.attempts += 1
            events.append(f"try:{self.attempts}")
            return self.attempts >= 2

        def release(self):
            events.append("release")

    async def immediate_loop(_service, stop_event, *, storage=None):
        events.append("loop")
        stop_event.set()

    monkeypatch.setattr(worker_module, "_WorkerLeaderLease", FakeLease)
    monkeypatch.setattr(worker_module, "run_reconciliation_loop", immediate_loop)

    asyncio.run(worker_module.run_worker())
    assert scrub_flags == [False, False]
    assert events == ["try:1", "try:2", "scrub", "loop", "release"]
