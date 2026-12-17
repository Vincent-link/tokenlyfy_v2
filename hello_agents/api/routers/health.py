"""Noa health, readiness, and Prometheus metrics endpoints."""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

import hello_agents.api.configuration as configuration_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import HealthResponse, ReadinessResponse
from hello_agents.observability.metrics import METRICS

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    production = services.production
    solana_trading = services.solana_trading
    rate_limiter = services.rate_limiter

    def _bounded_seconds(env_name: str, default: float, *, minimum: float = 1.0) -> float:
        try:
            return max(minimum, float(os.getenv(env_name, str(default))))
        except (TypeError, ValueError):
            return default

    def _check_database() -> bool:
        with _storage.connect() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return bool(row is not None and row[0] == 1)

    def _active_runtime_error(now: float) -> str | None:
        runtime_error_ttl = _bounded_seconds("LLM_RUNTIME_ERROR_TTL_SECONDS", 120.0)
        runtime_err = getattr(services, "llm_runtime_error", None)
        if not runtime_err:
            return None
        recorded_at = float(getattr(services, "llm_runtime_error_at", 0.0) or 0.0)
        if (now - recorded_at) < runtime_error_ttl:
            return runtime_err
        services.llm_runtime_error = None
        services.llm_runtime_error_at = 0.0
        return None

    def _current_llm_error(now: float) -> str | None:
        return services.llm_probe_error or _active_runtime_error(now)

    async def _check_llm_error_live() -> str | None:
        # Used only by /health/dependencies; /health/ready never waits on upstream LLM HTTP calls.
        reprobe_interval = _bounded_seconds("LLM_HEALTH_UNHEALTHY_REPROBE_SECONDS", 30.0)
        healthy_reprobe_interval = _bounded_seconds("LLM_HEALTH_REPROBE_SECONDS", 300.0)

        def _needs_reprobe(now: float) -> bool:
            checked_at = services.llm_probe_checked_at
            if checked_at <= 0.0:
                return True
            current_error = services.llm_probe_error
            elapsed = now - checked_at
            return (bool(current_error) and elapsed >= reprobe_interval) or (
                not current_error and elapsed >= healthy_reprobe_interval
            )

        if _needs_reprobe(time.monotonic()):
            async with services.get_llm_probe_lock():
                if _needs_reprobe(time.monotonic()):
                    try:
                        refreshed = await asyncio.to_thread(
                            configuration_module._probe_llm_api_key
                        )
                        services.llm_probe_error = refreshed
                        services.llm_probe_checked_at = time.monotonic()
                    except Exception:
                        services.llm_probe_checked_at = time.monotonic()
        return _current_llm_error(time.monotonic())

    async def _collect_infra_checks(llm_error: str | None) -> tuple[Dict[str, Any], bool]:
        checks: Dict[str, Any] = {
            "database": False,
            "llm": not bool(llm_error),
        }
        try:
            checks["database"] = await asyncio.to_thread(_check_database)
        except Exception as exc:
            if not production:
                checks["database_error"] = (
                    f"database check failed ({type(exc).__name__})"
                )

        ping_async = getattr(rate_limiter, "ping_async", None)
        redis_required = bool(getattr(rate_limiter, "_redis_url", None))
        if redis_required and callable(ping_async):
            try:
                checks["redis"] = bool(await ping_async())
            except Exception:
                checks["redis"] = False
        infra_ok = bool(
            checks["database"] and (checks.get("redis", True) if redis_required else True)
        )
        return checks, infra_ok

    @app.get("/health", responses={200: {"model": HealthResponse}})
    async def health():
        llm_error = _current_llm_error(time.monotonic())
        payload: Dict[str, Any] = {
            "status": "ok",
            "solana_trading_enabled": solana_trading.trading_enabled,
            "swap_api": "jupiter-v2",
            "database_dialect": getattr(getattr(_storage, "database", None), "dialect", "sqlite"),
        }
        if llm_error:
            payload["llm_ok"] = False
            if not production:
                payload["llm_error"] = llm_error
        else:
            payload["llm_ok"] = True
        return payload

    @app.get("/health/live")
    async def health_live():
        return {"status": "ok"}

    @app.get("/health/ready", responses={200: {"model": ReadinessResponse}})
    async def health_ready():
        # Container readiness checks only local core infrastructure (DB + Redis).
        # Cached LLM dependency state is exposed purely for observability so external
        # LLM outages never isolate wallet auth, portfolio, quotes, or swap execution.
        llm_error = _current_llm_error(time.monotonic())
        checks, infra_ok = await _collect_infra_checks(llm_error)
        if llm_error and not production:
            checks["llm_error"] = llm_error
        return JSONResponse(
            status_code=200 if infra_ok else 503,
            content={"status": "ready" if infra_ok else "degraded", "checks": checks},
        )

    @app.get(
        "/health/dependencies",
        include_in_schema=False,
        responses={200: {"model": ReadinessResponse}},
    )
    async def health_dependencies():
        llm_error = await _check_llm_error_live()
        checks, infra_ok = await _collect_infra_checks(llm_error)
        all_ok = bool(infra_ok and checks["llm"])
        if llm_error and not production:
            checks["llm_error"] = llm_error
        return JSONResponse(
            status_code=200 if all_ok else 503,
            content={"status": "ready" if all_ok else "degraded", "checks": checks},
        )

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics(request: Request):
        expected_token = (os.getenv("METRICS_AUTH_TOKEN") or "").strip()
        if production and not expected_token:
            return PlainTextResponse("Not Found\n", status_code=404)
        if expected_token:
            auth = str(request.headers.get("authorization") or "")
            supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            if not supplied or not hmac.compare_digest(supplied, expected_token):
                return PlainTextResponse("Unauthorized\n", status_code=401)
        db_stats_fn = getattr(getattr(_storage, "database", None), "pool_stats", None)
        db_pool_stats = db_stats_fn() if callable(db_stats_fn) else None
        body = METRICS.render_prometheus(db_pool_stats=db_pool_stats)
        return PlainTextResponse(
            content=body,
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    return app
