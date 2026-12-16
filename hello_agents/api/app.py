"""Compose Noa services, middleware, lifespan and HTTP routers."""

from __future__ import annotations
import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any
from fastapi import Request
from fastapi.responses import JSONResponse
from hello_agents.infrastructure.database import db_operational_errors
from hello_agents.infrastructure.http_client import aclose_http_clients
from hello_agents.observability.metrics import METRICS
from hello_agents.observability.structured_logging import (
    bind_trace_id,
    configure_structured_logging,
    reset_trace_id,
)
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.configuration as configuration_module
import hello_agents.api.memory_service as memory_service_module
import hello_agents.api.price_alerts as price_alerts_module
import hello_agents.api.trading_storage as trading_storage_module
import hello_agents.api.wallet_auth as wallet_auth_module
from .dependencies import ApplicationServices
from .http_support import build as build_request_policies
from .services.chat import build as build_chat_executor
from .routers.auth import build as build_auth_router
from .routers.alerts import build as build_alerts_router
from .routers.chat import build as build_chat_router
from .routers.trade_status import build as build_trade_status_router
from .routers.portfolio import build as build_portfolio_router
from .routers.activities import build as build_activities_router
from .routers.recommendations import build as build_recommendations_router
from .routers.memory import build as build_memory_router
from .routers.sessions import build as build_sessions_router
from .routers.context import build as build_context_router
from .routers.execution_audit import build as build_execution_audit_router
from .routers.health import build as build_health_router

logger = logging.getLogger(__name__)


def configured_threadpool_workers() -> int:
    """Return bounded threadpool size for asyncio.to_thread blocking workloads."""
    try:
        value = int(os.getenv("API_THREADPOOL_WORKERS", "32"))
    except (TypeError, ValueError):
        value = 32
    return max(4, min(256, value))


def create_app():
    """创建 API 实例；资源及配置在启动时装配，需要 trading-api 依赖。"""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass

    configuration_module._assert_safe_production_config()
    try:
        from hello_agents.core.deepseek_env import apply_deepseek_model_aliases

        apply_deepseek_model_aliases()
    except Exception:
        pass

    try:
        from fastapi import FastAPI, Request
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.responses import JSONResponse
        from starlette.middleware.trustedhost import TrustedHostMiddleware
    except ImportError:
        raise ImportError("需要 API 依赖：uv sync --frozen --extra trading-api")

    _storage = trading_storage_module.TradingStorage()
    profile_store = trading_storage_module.TradingProfileAdapter(_storage)
    memory_service = memory_service_module.MemoryService(_storage)
    push_service = price_alerts_module.WebPushService(_storage)
    price_alert_monitor = price_alerts_module.PriceAlertMonitor(_storage, push_service)
    auth_store = wallet_auth_module.WalletAuthStore(
        _storage, allowed_origins=configuration_module._wallet_auth_origins()
    )
    from hello_agents.api.rate_limit import create_rate_limiter
    from hello_agents.solana_trading import (
        JupiterClient,
        SolanaTradingService,
        TradeIntentStore,
    )
    from hello_agents.solana_trading.api import (
        build_solana_trading_router,
        configured_quote_request_budget,
    )

    trade_intents = TradeIntentStore(
        _storage,
        ttl_seconds=int(os.getenv("SOLANA_ORDER_TTL_SECONDS", "120")),
    )
    from hello_agents.coingecko import CoinGeckoOnchainClient

    jupiter_client = JupiterClient()
    coingecko_client = CoinGeckoOnchainClient()
    solana_trading = SolanaTradingService(jupiter_client, trade_intents)
    rate_limiter = create_rate_limiter()
    chat_runtime = chat_runtime_module.load_chat_runtime_config()
    expensive_rate_limits = (
        chat_runtime_module.load_expensive_endpoint_rate_limit_config()
    )
    turn_redis_url = (
        os.getenv("CHAT_TURN_REDIS_URL")
        or getattr(rate_limiter, "_redis_url", None)
        or ""
    ).strip()
    chat_turns = chat_runtime_module.create_session_turn_registry(
        chat_runtime, redis_url=turn_redis_url or None
    )
    auth_lookup_timeout_seconds = configured_quote_request_budget().auth_seconds
    allowed_cookie_write_origins = {
        origin.strip().rstrip("/")
        for origin in configuration_module._wallet_auth_origins()
        if origin.strip()
    }

    @asynccontextmanager
    async def lifespan(application: Any):
        task = None
        workers = configured_threadpool_workers()
        executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="noa-worker",
        )
        asyncio.get_running_loop().set_default_executor(executor)
        application.state.threadpool_workers = workers
        enabled = os.getenv("PRICE_ALERT_MONITOR_ENABLED", "0").lower() in (
            "1",
            "true",
            "yes",
        )
        if enabled:
            task = asyncio.create_task(price_alert_monitor.run())
            application.state.price_alert_task = task
        try:
            yield
        finally:
            price_alert_monitor.stop()
            if task:
                try:
                    await asyncio.wait_for(task, timeout=2)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    task.cancel()
            await jupiter_client.aclose()
            await coingecko_client.aclose()
            aclose_limiter = getattr(rate_limiter, "aclose", None)
            if callable(aclose_limiter):
                await aclose_limiter()
            aclose_turns = getattr(chat_turns, "aclose", None)
            if callable(aclose_turns):
                await aclose_turns()
            close_storage = getattr(_storage, "close", None)
            if callable(close_storage):
                close_storage()
            await aclose_http_clients()
            executor.shutdown(wait=False)

    production = (
        os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or ""
    ).strip().lower() in {
        "production",
        "prod",
    }
    trusted_hosts = configuration_module._trusted_hosts(production=production)
    app = FastAPI(
        title="Noa Onchain API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    configure_structured_logging()

    async def _handle_database_error(request: Request, exc: Exception):
        trace_id = getattr(request.state, "trace_id", "")
        logger.warning(
            "database_request_unavailable path=%s exception_type=%s trace_id=%s",
            request.url.path,
            type(exc).__name__,
            trace_id,
        )
        response = JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "code": "SERVICE_UNAVAILABLE",
                "error": "数据服务暂时繁忙，请稍后重试",
                "retryable": True,
            },
        )
        if trace_id:
            response.headers["X-Request-Id"] = trace_id
        return response

    for db_error_cls in db_operational_errors():
        app.add_exception_handler(db_error_cls, _handle_database_error)

    def _metric_path(request: Request, *, fallback: str = "__unmatched__") -> str:
        route = request.scope.get("route")
        route_path = getattr(route, "path", None)
        if isinstance(route_path, str) and route_path:
            return route_path
        return fallback

    @app.middleware("http")
    async def set_request_context(request: Request, call_next):
        started_at = time.monotonic()
        trace_id, trace_token = bind_trace_id(request.headers.get("x-request-id"))
        request.state.trace_id = trace_id
        if request.method.upper() in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        } and request.cookies.get("tokenlyfy_session"):
            request_origin = (
                str(request.headers.get("origin") or "").strip().rstrip("/")
            )
            if not request_origin or request_origin not in allowed_cookie_write_origins:
                response = JSONResponse(
                    status_code=403,
                    content={
                        "ok": False,
                        "code": "CSRF_ORIGIN_REJECTED",
                        "error": "请求来源无法验证，请刷新页面后重试",
                    },
                )
                response.headers["X-Request-Id"] = trace_id
                response.headers["X-Content-Type-Options"] = "nosniff"
                response.headers["X-Frame-Options"] = "DENY"
                response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
                response.headers["Permissions-Policy"] = (
                    "camera=(), microphone=(), geolocation=()"
                )
                METRICS.observe_http_request(
                    method=request.method,
                    path=_metric_path(request, fallback="__csrf_rejected__"),
                    status_code=403,
                    duration_seconds=time.monotonic() - started_at,
                )
                reset_trace_id(trace_token)
                return response
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Request-Id"] = trace_id
            if (
                request.url.path.startswith("/wallet/auth/")
                or request.url.path == "/wallet/link"
            ):
                response.headers.setdefault("Cache-Control", "no-store")
                response.headers.setdefault("Pragma", "no-cache")
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault(
                "Referrer-Policy", "strict-origin-when-cross-origin"
            )
            response.headers.setdefault(
                "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
            )
            return response
        finally:
            METRICS.observe_http_request(
                method=request.method,
                path=_metric_path(request),
                status_code=status_code,
                duration_seconds=time.monotonic() - started_at,
            )
            reset_trace_id(trace_token)

    # Starlette prepends middleware on each add_middleware call, so register
    # from innermost (set_request_context) to outermost (TrustedHostMiddleware).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=configuration_module._cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    # Outermost user middleware: reject Host attacks before CORS, CSRF,
    # authentication, rate limiting, or route work.
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=trusted_hosts,
        www_redirect=False,
    )
    app.include_router(
        build_solana_trading_router(
            solana_trading,
            auth_store,
            rate_limiter,
            client_ip_resolver=lambda request: (
                chat_runtime_module.client_ip_for_rate_limit(request, chat_runtime)
            ),
        )
    )
    _llm_probe_error = configuration_module._probe_llm_api_key()
    if _llm_probe_error:
        logger.warning("llm_api_key_probe_failed detail=%s", _llm_probe_error)
    else:
        logger.info("llm_api_key_probe_ok")

    services = ApplicationServices(
        storage=_storage,
        profile_store=profile_store,
        memory_service=memory_service,
        push_service=push_service,
        auth_store=auth_store,
        trade_intents=trade_intents,
        solana_trading=solana_trading,
        rate_limiter=rate_limiter,
        chat_runtime=chat_runtime,
        expensive_rate_limits=expensive_rate_limits,
        chat_turns=chat_turns,
        auth_lookup_timeout_seconds=auth_lookup_timeout_seconds,
        production=production,
        llm_probe_error=_llm_probe_error,
        coingecko_client=coingecko_client,
    )
    (
        services.chat_rate_limit_response,
        services.expensive_endpoint_rate_limit_response,
        services.chat_problem_response,
    ) = build_request_policies(services)
    services.execute_chat_turn = build_chat_executor(services)
    app.state.services = services
    app.include_router(build_auth_router(services))
    app.include_router(build_alerts_router(services))
    app.include_router(build_chat_router(services))
    app.include_router(build_trade_status_router(services))
    app.include_router(build_portfolio_router(services))
    app.include_router(build_activities_router(services))
    app.include_router(build_recommendations_router(services))
    app.include_router(build_memory_router(services))
    app.include_router(build_sessions_router(services))
    app.include_router(build_context_router(services))
    app.include_router(build_execution_audit_router(services))
    app.include_router(build_health_router(services))
    _mount_optional_static_frontend(app)
    return app


def _mount_optional_static_frontend(app: Any) -> None:
    """Optionally serve a prebuilt Vite SPA from the same FastAPI process.

    Enabled only when `SERVE_STATIC_FRONTEND_DIR` points to a built `dist/`
    directory containing `index.html` (used by single-container cloud demos
    such as Render / Railway). API routes registered above always take priority.
    """
    from pathlib import Path

    raw_dir = (os.getenv("SERVE_STATIC_FRONTEND_DIR") or "").strip()
    if not raw_dir:
        return
    static_root = Path(raw_dir).resolve()
    index_file = static_root / "index.html"
    if not index_file.is_file():
        return

    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    assets_dir = static_root / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    spa_paths = {
        "",
        "chat",
        "discover",
        "execution-guard",
        "portfolio",
        "history",
        "alerts",
        "login",
        "register",
    }

    @app.get("/", include_in_schema=False)
    async def serve_spa_root():
        return FileResponse(index_file)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa_fallback(full_path: str):
        clean = full_path.strip("/")
        if clean in spa_paths:
            return FileResponse(index_file)
        candidate = (static_root / clean).resolve()
        if candidate.is_file() and candidate.is_relative_to(static_root):
            return FileResponse(candidate)
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
