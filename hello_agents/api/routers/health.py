"""Noa health responsibilities."""

from __future__ import annotations
import logging
from typing import Any, Dict
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from hello_agents.api.dependencies import ApplicationServices

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _llm_probe_error = services.llm_probe_error
    _storage = services.storage
    production = services.production
    solana_trading = services.solana_trading

    @app.get("/health")
    async def health():
        payload: Dict[str, Any] = {
            "status": "ok",
            "solana_trading_enabled": solana_trading.trading_enabled,
            "swap_api": "jupiter-v2",
        }
        if _llm_probe_error:
            payload["llm_ok"] = False
            if not production:
                payload["llm_error"] = _llm_probe_error
        else:
            payload["llm_ok"] = True
        return payload

    @app.get("/health/live")
    async def health_live():
        return {"status": "ok"}

    @app.get("/health/ready")
    async def health_ready():
        checks: Dict[str, Any] = {"database": False, "llm": not bool(_llm_probe_error)}
        try:
            with _storage.connect() as conn:
                checks["database"] = conn.execute("SELECT 1").fetchone()[0] == 1
        except Exception as exc:
            if not production:
                checks["database_error"] = (
                    f"database check failed ({type(exc).__name__})"
                )
        ready = bool(checks["database"] and checks["llm"])
        if _llm_probe_error:
            if not production:
                checks["llm_error"] = _llm_probe_error
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "degraded", "checks": checks},
        )

    return app
