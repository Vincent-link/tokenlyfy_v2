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
import hello_agents.agents.engine as engine_module
from hello_agents.agents.tool_use_agent import configure_tool_worker_slots
from hello_agents.core.providers import aclose_provider_pools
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
import hello_agents.api.follow_up_suggestions as follow_up_suggestions_module
from hello_agents.api.i18n import (
    bind_locale,
    parse_accept_language,
    reset_locale,
    t,
)
import hello_agents.api.memory_service as memory_service_module
import hello_agents.api.price_alerts as price_alerts_module
import hello_agents.api.solana_activities as solana_activities_module
import hello_agents.api.trading_storage as trading_storage_module
import hello_agents.api.wallet_auth as wallet_auth_module
from .dependencies import ApplicationServices
from .executors import shutdown_executors
from .http_support import build as build_request_policies
from .schemas import register_openapi_schema_customizer
from .services.auth import AuthHttpError
from .settings import load_settings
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
    return load_settings().api_threadpool_workers


def _execution_audit_enabled() -> bool:
    return load_settings().execution_audit_enabled


def _bounded_probe_seconds(env_name: str, default: float) -> float:
    try:
        return max(1.0, float(os.getenv(env_name, str(default))))
    except (TypeError, ValueError):
        return default


def create_app():
    """创建 API 实例；资源及配置在启动时装配，需要 trading-api 依赖。"""
    if not os.getenv("PYTEST_CURRENT_TEST") and os.getenv("NOA_SKIP_DOTENV") != "1":
        try:
            from dotenv import load_dotenv

            load_dotenv()
        except Exception:
            pass

    configuration_module.assert_api_production_config()
    settings = load_settings()
    configure_tool_worker_slots(settings.trading_tool_max_concurrency)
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
        _storage,
        allowed_origins=configuration_module._wallet_auth_origins(),
        settings=settings,
    )
    from hello_agents.api.rate_limit import create_rate_limiter
    from hello_agents.solana_trading import (
        JupiterClient,
        SolanaTradingService,
        TradeIntentStore,
    )
    from hello_agents.solana_trading.models import (
        SwapExecutionRequest,
        SwapOrderRequest,
    )
    from hello_agents.api.routers.solana_trading import (
        build_solana_trading_router,
        configured_quote_request_budget,
    )

    trade_intents = TradeIntentStore(
        _storage,
        ttl_seconds=settings.solana_order_ttl_seconds,
        run_startup_scrub=False,
    )
    coingecko_client = None
    if settings.execution_audit_enabled:
        from hello_agents.coingecko import CoinGeckoOnchainClient

        coingecko_client = CoinGeckoOnchainClient()

    jupiter_client = JupiterClient()
    solana_trading = SolanaTradingService(
        jupiter_client,
        trade_intents,
        coingecko_client=coingecko_client,
    )
    rate_limiter = create_rate_limiter()
    chat_runtime = chat_runtime_module.load_chat_runtime_config()
    expensive_rate_limits = (
        chat_runtime_module.load_expensive_endpoint_rate_limit_config()
    )
    turn_redis_url = (
        settings.chat_turn_redis_url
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
        probe_task = None
        probe_stop_event = asyncio.Event()
        workers = settings.api_threadpool_workers
        if (
            engine_module._OBSERVER_SLOTS is None
            and not (os.getenv("TRADING_OBSERVER_MAX_CONCURRENCY") or "").strip()
        ):
            engine_module.configure_observer_slots(max(48, workers))
        executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="noa-worker",
        )
        asyncio.get_running_loop().set_default_executor(executor)
        application.state.threadpool_workers = workers

        async def _llm_probe_loop() -> None:
            logged_initial = False
            while not probe_stop_event.is_set():
                unhealthy_interval = _bounded_probe_seconds(
                    "LLM_HEALTH_UNHEALTHY_REPROBE_SECONDS", 30.0
                )
                healthy_interval = _bounded_probe_seconds(
                    "LLM_HEALTH_REPROBE_SECONDS", 300.0
                )
                try:
                    lock = services.get_llm_probe_lock()
                    async with lock:
                        now = time.monotonic()
                        checked_at = services.llm_probe_checked_at
                        current_error = services.llm_probe_error
                        needs_probe = (
                            checked_at <= 0.0
                            or (bool(current_error) and (now - checked_at) >= unhealthy_interval)
                            or (not current_error and (now - checked_at) >= healthy_interval)
                        )
                        if needs_probe:
                            try:
                                refreshed = await configuration_module._probe_llm_api_key_async()
                                services.llm_probe_error = refreshed
                                services.llm_probe_checked_at = time.monotonic()
                            except Exception:
                                services.llm_probe_checked_at = time.monotonic()
                            if not logged_initial:
                                logged_initial = True
                                if services.llm_probe_error:
                                    logger.warning(
                                        "llm_api_key_probe_failed detail=%s",
                                        services.llm_probe_error,
                                    )
                                else:
                                    logger.info("llm_api_key_probe_ok")
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
                wait_for_seconds = (
                    unhealthy_interval if services.llm_probe_error else healthy_interval
                )
                try:
                    await asyncio.wait_for(probe_stop_event.wait(), timeout=wait_for_seconds)
                except asyncio.TimeoutError:
                    continue

        probe_task = asyncio.create_task(_llm_probe_loop())
        application.state.llm_probe_task = probe_task
        if settings.price_alert_monitor_enabled:
            task = asyncio.create_task(price_alert_monitor.run())
            application.state.price_alert_task = task
        try:
            yield
        finally:
            probe_stop_event.set()
            if probe_task is not None and not probe_task.done():
                probe_task.cancel()
                try:
                    await probe_task
                except asyncio.CancelledError:
                    pass
            price_alert_monitor.stop()
            if task:
                try:
                    await asyncio.wait_for(task, timeout=2)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    task.cancel()
            await jupiter_client.aclose()
            if coingecko_client is not None:
                await coingecko_client.aclose()
            aclose_limiter = getattr(rate_limiter, "aclose", None)
            if callable(aclose_limiter):
                await aclose_limiter()
            aclose_turns = getattr(chat_turns, "aclose", None)
            if callable(aclose_turns):
                await aclose_turns()
            await follow_up_suggestions_module.aclose_selector_clients()
            await aclose_provider_pools()
            await aclose_http_clients()
            solana_activities_module.shutdown_activity_executor(wait=False)
            shutdown_executors(wait_critical_db=True)
            METRICS.cleanup_process_file()
            # Drain in-flight asyncio.to_thread DB tasks before closing storage handles.
            executor.shutdown(wait=True, cancel_futures=True)
            close_storage = getattr(_storage, "close", None)
            if callable(close_storage):
                close_storage()

    production = settings.production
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
                "error": t("error.service_unavailable"),
                "retryable": True,
            },
        )
        if trace_id:
            response.headers["X-Request-Id"] = trace_id
        return response

    for db_error_cls in db_operational_errors():
        app.add_exception_handler(db_error_cls, _handle_database_error)

    async def _handle_auth_error(request: Request, exc: AuthHttpError):
        trace_id = getattr(request.state, "trace_id", "")
        response = JSONResponse(status_code=exc.status_code, content=exc.content)
        if trace_id:
            response.headers["X-Request-Id"] = trace_id
        return response

    app.add_exception_handler(AuthHttpError, _handle_auth_error)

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
        locale, locale_token = bind_locale(
            parse_accept_language(request.headers.get("accept-language"))
        )
        request.state.locale = locale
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
                        "error": t("error.csrf_origin_rejected"),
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
                reset_locale(locale_token)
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
            reset_locale(locale_token)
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
        llm_probe_error=None,
        llm_probe_checked_at=0.0,
        coingecko_client=coingecko_client,
        settings=settings,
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
    if _execution_audit_enabled():
        app.include_router(build_execution_audit_router(services))
    app.include_router(build_health_router(services))
    register_openapi_schema_customizer(
        app,
        extra_models=(SwapOrderRequest, SwapExecutionRequest),
    )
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
        "portfolio",
        "history",
        "alerts",
        "login",
        "register",
    }
    if _execution_audit_enabled():
        spa_paths.add("execution-guard")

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
