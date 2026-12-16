from __future__ import annotations

import asyncio
import logging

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
