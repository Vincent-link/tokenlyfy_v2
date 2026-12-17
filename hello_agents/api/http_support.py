"""HTTP rate limits, request budgets and stable error responses."""

from __future__ import annotations
import asyncio
import logging
from typing import Any
from fastapi.responses import JSONResponse
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.diagnostics as diagnostics_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.i18n import t
from hello_agents.api.rate_limit import allow_rate_limit
from hello_agents.observability.metrics import METRICS

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    chat_runtime = services.chat_runtime
    expensive_rate_limits = services.expensive_rate_limits
    rate_limiter = services.rate_limiter

    async def _chat_rate_limit_response(req: Any, user_id: str) -> Any:
        client_host = chat_runtime_module.client_ip_for_rate_limit(req, chat_runtime)
        try:
            user_allowed, ip_allowed = await asyncio.gather(
                allow_rate_limit(
                    rate_limiter,
                    f"chat-user:{user_id}",
                    limit=chat_runtime.user_rate_limit,
                    window_seconds=chat_runtime.rate_window_seconds,
                ),
                allow_rate_limit(
                    rate_limiter,
                    f"chat-ip:{client_host}",
                    limit=chat_runtime.ip_rate_limit,
                    window_seconds=chat_runtime.rate_window_seconds,
                ),
            )
        except Exception as exc:
            diagnostics_module._log_safe_failure("chat_rate_limiter_failed_closed", exc)
            METRICS.inc_rate_limit_rejection("chat-fail-closed")
            user_allowed = ip_allowed = False
        if user_allowed and ip_allowed:
            return None
        return JSONResponse(
            status_code=429,
            content={
                "ok": False,
                "code": "CHAT_RATE_LIMITED",
                "error": t("error.rate_limited"),
            },
            headers={"Retry-After": str(chat_runtime.rate_window_seconds)},
        )

    async def _expensive_endpoint_rate_limit_response(
        req: Any,
        user_id: str,
        *,
        bucket: str,
        user_limit: int,
        ip_limit: int,
        code: str,
    ) -> Any:
        """Consume a shared user+IP budget, failing closed on limiter errors."""

        client_host = chat_runtime_module.client_ip_for_rate_limit(req, chat_runtime)
        try:
            user_allowed, ip_allowed = await asyncio.gather(
                allow_rate_limit(
                    rate_limiter,
                    f"expensive:{bucket}:user:{user_id}",
                    limit=user_limit,
                    window_seconds=expensive_rate_limits.window_seconds,
                ),
                allow_rate_limit(
                    rate_limiter,
                    f"expensive:{bucket}:ip:{client_host}",
                    limit=ip_limit,
                    window_seconds=expensive_rate_limits.window_seconds,
                ),
            )
        except Exception as exc:
            diagnostics_module._log_safe_failure(
                "expensive_endpoint_rate_limiter_failed_closed", exc
            )
            METRICS.inc_rate_limit_rejection(f"expensive:{bucket}:fail-closed")
            user_allowed = ip_allowed = False
        if user_allowed and ip_allowed:
            return None
        return JSONResponse(
            status_code=429,
            content={
                "ok": False,
                "code": code,
                "error": t("error.rate_limited"),
            },
            headers={"Retry-After": str(expensive_rate_limits.window_seconds)},
        )

    def _chat_problem_response(problem: chat_runtime_module.ChatRequestProblem) -> Any:
        return JSONResponse(status_code=problem.status_code, content=problem.payload())

    return (
        _chat_rate_limit_response,
        _expensive_endpoint_rate_limit_response,
        _chat_problem_response,
    )
