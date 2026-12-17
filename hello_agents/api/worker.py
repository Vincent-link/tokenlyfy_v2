"""Dedicated background worker for alerts and durable trade reconciliation."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
from pathlib import Path
import signal
import sys
import time
from typing import Any

from dotenv import load_dotenv

import hello_agents.api.configuration as configuration_module
from .price_alerts import (
    PriceAlertMonitor,
    WebPushService,
    price_alert_monitor_enabled,
)
from .settings import load_settings
from .trading_storage import TradingStorage
from hello_agents.infrastructure.http_client import aclose_http_clients
from hello_agents.observability.structured_logging import configure_structured_logging
from hello_agents.solana_trading import JupiterClient, SolanaTradingService, TradeIntentStore

logger = logging.getLogger(__name__)

_RECOVERY_SWITCHES = (
    "SOLANA_TRADING_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)
_TRUE_VALUES = {"1", "true", "yes", "on"}
_WORKER_LEADER_LOCK_ID = int.from_bytes(
    hashlib.blake2b(b"noa:worker:leader", digest_size=8).digest(),
    "big",
    signed=True,
)


class _WorkerLeaderLease:
    """Single-leader lease preventing duplicate reconciliation/alert ticks across worker replicas."""

    def __init__(self, database: Any = None, *, lock_path: str | None = None) -> None:
        self._database = database
        self._explicit_lock_path = (
            lock_path if lock_path is not None else (os.getenv("WORKER_LEADER_LOCK_PATH") or "").strip()
        )
        self._pg_conn: Any = None
        self._fd: int | None = None

    def try_acquire(self) -> bool:
        if self._pg_conn is not None or self._fd is not None:
            return True
        db = self._database
        if getattr(db, "dialect", "sqlite") == "postgresql" and callable(
            getattr(db, "open_connection", None)
        ):
            conn = db.open_connection()
            try:
                cur = conn.execute(f"SELECT pg_try_advisory_lock({_WORKER_LEADER_LOCK_ID})")
                row = cur.fetchone() if cur is not None else None
                acquired = False
                if isinstance(row, dict):
                    acquired = bool(next(iter(row.values()), False))
                elif row:
                    acquired = bool(row[0])
                if acquired:
                    self._pg_conn = conn
                    return True
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            return False

        if self._explicit_lock_path:
            try:
                import fcntl
            except ImportError:
                return True
            lock_file = Path(self._explicit_lock_path)
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                return False
            self._fd = fd
            return True

        return True

    def release(self) -> None:
        if self._pg_conn is not None:
            conn = self._pg_conn
            self._pg_conn = None
            try:
                conn.execute(f"SELECT pg_advisory_unlock({_WORKER_LEADER_LOCK_ID})")
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        if self._fd is not None:
            fd = self._fd
            self._fd = None
            try:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


def _can_write_under(directory: Path) -> bool:
    """Return True if ``directory`` (or its nearest existing ancestor) is writable."""
    probe = directory.expanduser()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not probe.exists():
        return False
    statvfs = getattr(os, "statvfs", None)
    st_rdonly = getattr(os, "ST_RDONLY", 0)
    if callable(statvfs) and st_rdonly:
        try:
            if statvfs(probe).f_flag & st_rdonly:
                return False
        except OSError:
            return False
    return os.access(probe, os.W_OK | os.X_OK)


def worker_heartbeat_path() -> Path:
    explicit = (os.getenv("WORKER_HEARTBEAT_PATH") or "").strip()
    if explicit:
        return Path(explicit)
    db_path = (os.getenv("USER_PROFILE_DB_PATH") or "").strip()
    if db_path:
        db_parent = Path(db_path).expanduser().resolve().parent
        if _can_write_under(db_parent):
            return db_parent / "worker-heartbeat"
    state_dir = Path.home() / ".local" / "state" / "noa"
    if _can_write_under(state_dir):
        return state_dir / "worker-heartbeat"
    # Read-only containers (e.g. managed PostgreSQL without /app/memory_data)
    # mount /tmp as writable tmpfs.
    return Path("/tmp/noa-worker-heartbeat")


def touch_worker_heartbeat(path: Path | None = None) -> Path:
    target = path or worker_heartbeat_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not (os.getenv("WORKER_HEARTBEAT_PATH") or "").strip():
        try:
            os.chmod(target.parent, 0o700)
        except OSError:
            pass
    tmp = target.with_suffix(target.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, f"{time.time():.3f}\n".encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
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
        # Fail closed in every environment when a stage gate is unset.
        return False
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
        # Re-read in-process env switches before each replay (tests or updated env);
        # external container env updates still require recreating/restarting the worker.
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
    if not os.getenv("PYTEST_CURRENT_TEST") and os.getenv("NOA_SKIP_DOTENV") != "1":
        load_dotenv()
    configuration_module.assert_worker_production_config()
    settings = load_settings()
    storage = TradingStorage()
    monitor = build_price_alert_monitor(storage)
    jupiter = JupiterClient()
    trading = SolanaTradingService(
        jupiter,
        TradeIntentStore(
            storage,
            ttl_seconds=settings.solana_order_ttl_seconds,
            run_startup_scrub=False,
        ),
    )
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
    lease = _WorkerLeaderLease(getattr(storage, "database", None))
    try:
        retry_seconds = max(0.05, float(os.getenv("WORKER_LEADER_RETRY_SECONDS", "5")))
    except ValueError:
        retry_seconds = 5.0
    tasks: list[asyncio.Task[None]] = []
    try:
        acquired = await asyncio.to_thread(lease.try_acquire)
        while not acquired and not stop_event.is_set():
            try:
                touch_worker_heartbeat()
            except OSError:
                pass
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=retry_seconds)
            except asyncio.TimeoutError:
                pass
            if stop_event.is_set():
                break
            acquired = await asyncio.to_thread(lease.try_acquire)

        if acquired and not stop_event.is_set():
            scrub = getattr(trading.intents, "run_maintenance_scrub", None)
            if callable(scrub):
                try:
                    await asyncio.to_thread(scrub)
                except Exception as exc:
                    logger.info(
                        "trade intent maintenance scrub failed exception_type=%s",
                        type(exc).__name__,
                    )
            reconciliation_task = asyncio.create_task(
                run_reconciliation_loop(trading, stop_event, storage=storage)
            )
            tasks = [reconciliation_task]
            if monitor is not None:
                tasks.insert(0, asyncio.create_task(monitor.run()))
            await asyncio.gather(*tasks)
    finally:
        if monitor is not None:
            monitor.stop()
        stop_event.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.to_thread(lease.release)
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
    configure_structured_logging()
    asyncio.run(run_worker())


if __name__ == "__main__":
    main()
