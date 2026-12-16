"""Dedicated background worker for alerts and durable trade reconciliation."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path
import signal
import sys
import time

from dotenv import load_dotenv

from .price_alerts import (
    PriceAlertMonitor,
    WebPushService,
    price_alert_monitor_enabled,
)
from .trading_storage import TradingStorage
from hello_agents.infrastructure.http_client import aclose_http_clients
from hello_agents.solana_trading import JupiterClient, SolanaTradingService, TradeIntentStore

logger = logging.getLogger(__name__)

_RECOVERY_SWITCHES = (
    "SOLANA_TRADING_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)
_TRUE_VALUES = {"1", "true", "yes", "on"}
_DEFAULT_HEARTBEAT_PATH = "/tmp/worker-heartbeat"


def worker_heartbeat_path() -> Path:
    return Path(os.getenv("WORKER_HEARTBEAT_PATH", _DEFAULT_HEARTBEAT_PATH))


def touch_worker_heartbeat(path: Path | None = None) -> Path:
    target = path or worker_heartbeat_path()
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(f"{time.time():.3f}\n", encoding="utf-8")
    tmp.replace(target)
    return target


def check_worker_heartbeat(
    *,
    path: Path | None = None,
    max_age_seconds: float | None = None,
) -> bool:
    target = path or worker_heartbeat_path()
    if max_age_seconds is None:
        try:
            max_age_seconds = max(
                15.0,
                float(os.getenv("WORKER_HEARTBEAT_MAX_AGE_SECONDS", "90")),
            )
        except ValueError:
            max_age_seconds = 90.0
    try:
        raw = target.read_text(encoding="utf-8").strip()
        ts = float(raw)
    except (OSError, ValueError):
        return False
    return (time.time() - ts) <= max_age_seconds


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
    last_heartbeat = time.monotonic()
    for intent in await asyncio.to_thread(service.intents.list_reconcilable, limit=limit):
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
        now_monotonic = time.monotonic()
        if now_monotonic - last_heartbeat >= 10.0:
            try:
                touch_worker_heartbeat()
            except OSError:
                pass
            last_heartbeat = now_monotonic
    return reconciled


async def run_reconciliation_loop(
    service: SolanaTradingService,
    stop_event: asyncio.Event,
    storage: TradingStorage | None = None,
) -> None:
    interval = max(10, int(os.getenv("TRADE_RECONCILE_INTERVAL_SECONDS", "20")))
    limit = max(1, min(int(os.getenv("TRADE_RECONCILE_BATCH_SIZE", "100")), 500))
    while not stop_event.is_set():
        try:
            expire_intents = getattr(service.intents, "expire_due_awaiting_signatures", None)
            if callable(expire_intents):
                await asyncio.to_thread(expire_intents)
            if storage is not None:
                expire_alerts = getattr(storage, "expire_due_price_alerts", None)
                if callable(expire_alerts):
                    await asyncio.to_thread(expire_alerts)
            await reconcile_pending_trades(service, limit=limit)
        except Exception as exc:
            logger.info(
                "trade reconciliation tick failed exception_type=%s",
                type(exc).__name__,
            )
        try:
            touch_worker_heartbeat()
        except OSError:
            pass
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
    try:
        touch_worker_heartbeat()
    except OSError:
        pass
    reconciliation_task = asyncio.create_task(
        run_reconciliation_loop(trading, stop_event, storage=storage)
    )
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
        await aclose_http_clients()
        storage.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Noa background worker")
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="Verify worker heartbeat freshness and exit 0/1.",
    )
    args = parser.parse_args(argv)
    if args.healthcheck:
        raise SystemExit(0 if check_worker_heartbeat() else 1)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
