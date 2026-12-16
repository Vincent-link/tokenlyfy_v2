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

    llm_state: Dict[str, Any] = {
        "error": services.llm_probe_error,
        "checked_at": time.monotonic(),
    }
    _reprobe_interval_seconds = 30.0

    def _check_database() -> bool:
        with _storage.connect() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return bool(row is not None and row[0] == 1)

    async def _check_llm_error() -> str | None:
        # If startup probe failed, dynamically re-probe periodically so readiness
        # recovers automatically once credentials or upstream connectivity heal.
        current_error = llm_state["error"]
        if current_error and (time.monotonic() - llm_state["checked_at"]) >= _reprobe_interval_seconds:
            try:
                refreshed = await asyncio.to_thread(configuration_module._probe_llm_api_key)
                llm_state["error"] = refreshed
                llm_state["checked_at"] = time.monotonic()
                return refreshed
            except Exception:
                llm_state["checked_at"] = time.monotonic()
                return current_error
        return current_error

    @app.get("/health", responses={200: {"model": HealthResponse}})
    async def health():
        llm_error = llm_state["error"]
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
        llm_error = await _check_llm_error()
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

        ready = bool(
            checks["database"]
            and checks["llm"]
            and (checks.get("redis", True) if redis_required else True)
        )
        if llm_error and not production:
            checks["llm_error"] = llm_error
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "degraded", "checks": checks},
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
