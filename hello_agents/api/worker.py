"""Dedicated background worker for alerts and durable trade reconciliation."""

from __future__ import annotations

import asyncio
import logging
import os
import signal

from dotenv import load_dotenv

from .price_alerts import (
    PriceAlertMonitor,
    WebPushService,
    price_alert_monitor_enabled,
)
from .trading_storage import TradingStorage
from hello_agents.solana_trading import JupiterClient, SolanaTradingService, TradeIntentStore

logger = logging.getLogger(__name__)

_RECOVERY_SWITCHES = (
    "SOLANA_TRADING_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)
_TRUE_VALUES = {"1", "true", "yes", "on"}


def _is_production() -> bool:
    environment = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    return environment in {"production", "prod"}


def _recovery_switch_enabled(name: str) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        # Local/test runs preserve the historical enabled-by-default behaviour.
        # Production deliberately fails closed when an operator omitted a gate.
        return not _is_production()
    return raw.strip().lower() in _TRUE_VALUES


def trade_recovery_enabled() -> bool:
    """Return whether durable submissions may be replayed on this tick."""

    pipeline_v2 = os.getenv("SOLANA_TRADE_PIPELINE_V2")
    if pipeline_v2 is not None and pipeline_v2.strip():
        if pipeline_v2.strip().lower() not in _TRUE_VALUES:
            return False
    return all(_recovery_switch_enabled(name) for name in _RECOVERY_SWITCHES)


async def reconcile_pending_trades(service: SolanaTradingService, *, limit: int = 100) -> int:
    """Recover the exact persisted submission, then reconcile canonical chain state."""
    if not _recovery_switch_enabled("SOLANA_RECONCILE_ENABLED"):
        logger.warning("trade reconciliation skipped because reconciliation is disabled")
        return 0
    reconciled = 0
    for intent in service.intents.list_reconcilable(limit=limit):
        # Re-read the environment before every replay. Operators can close a
        # switch while a batch is running without waiting for the next tick.
        if not _recovery_switch_enabled("SOLANA_RECONCILE_ENABLED"):
            logger.warning("trade reconciliation batch stopped by reconciliation switch")
            break
        try:
            operation = service.recover_submission if trade_recovery_enabled() else service.reconcile_intent
            await operation(
                user_id=str(intent["user_id"]),
                wallet_address=str(intent["wallet_address"]),
                request_id=str(intent["request_id"]),
            )
            reconciled += 1
        except Exception as exc:
            logger.info(
                "trade reconciliation failed for request_id=%s exception_type=%s",
                intent.get("request_id"),
                type(exc).__name__,
            )
    return reconciled


async def run_reconciliation_loop(
    service: SolanaTradingService,
    stop_event: asyncio.Event,
) -> None:
    interval = max(10, int(os.getenv("TRADE_RECONCILE_INTERVAL_SECONDS", "20")))
    limit = max(1, min(int(os.getenv("TRADE_RECONCILE_BATCH_SIZE", "100")), 500))
    while not stop_event.is_set():
        try:
            await reconcile_pending_trades(service, limit=limit)
        except Exception as exc:
            logger.info(
                "trade reconciliation tick failed exception_type=%s",
                type(exc).__name__,
            )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


def build_price_alert_monitor(storage: TradingStorage) -> PriceAlertMonitor | None:
    """Build the monitor only behind the explicit production safety switch."""

    if not price_alert_monitor_enabled():
        return None
    # WebPushService deliberately fails fast when explicit VAPID keys are absent.
    return PriceAlertMonitor(storage, WebPushService(storage))


async def run_worker() -> None:
    load_dotenv()
    storage = TradingStorage()
    monitor = build_price_alert_monitor(storage)
    jupiter = JupiterClient()
    trading = SolanaTradingService(jupiter, TradeIntentStore(storage))
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stop() -> None:
        if monitor is not None:
            monitor.stop()
        stop_event.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop)
        except NotImplementedError:
            pass
    logger.info("Noa background worker started")
    reconciliation_task = asyncio.create_task(run_reconciliation_loop(trading, stop_event))
    tasks = [reconciliation_task]
    if monitor is not None:
        tasks.insert(0, asyncio.create_task(monitor.run()))
    try:
        await asyncio.gather(*tasks)
    finally:
        if monitor is not None:
            monitor.stop()
        stop_event.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await jupiter.aclose()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
