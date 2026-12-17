"""Typed runtime settings loaded on demand after dotenv resolution."""

from __future__ import annotations

import os
from typing import Mapping, Optional

from pydantic import BaseModel, ConfigDict

_TRUE_VALUES = {"1", "true", "yes", "on"}


def _env_str(env: Mapping[str, str], name: str, default: str = "") -> str:
    raw = env.get(name)
    if raw is None:
        return default
    return str(raw).strip()


def _env_optional_str(env: Mapping[str, str], name: str) -> Optional[str]:
    raw = _env_str(env, name, "")
    return raw or None


def _env_bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in _TRUE_VALUES


def _env_bounded_int(
    env: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int:
    try:
        value = int(env.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    if value < minimum:
        value = minimum
    if maximum is not None and value > maximum:
        value = maximum
    return value


class AppSettings(BaseModel):
    """Runtime settings materialized from the active environment per startup/call."""

    model_config = ConfigDict(frozen=True)

    app_env: str = "development"
    production: bool = False
    solana_order_ttl_seconds: int = 120
    execution_audit_enabled: bool = False
    price_alert_monitor_enabled: bool = False
    api_threadpool_workers: int = 32
    trading_tool_max_concurrency: int = 32
    wallet_auth_nonce_ttl_minutes: int = 10
    wallet_auth_session_ttl_days: int = 7
    wallet_auth_idle_ttl_minutes: int = 60
    wallet_auth_touch_interval_seconds: int = 300
    wallet_auth_app_name: str = "Noa"
    wallet_auth_statement: str = (
        "Sign in to Noa. This request does not trigger a blockchain transaction or gas fee."
    )
    worker_heartbeat_path: Optional[str] = None
    chat_turn_redis_url: Optional[str] = None
    prometheus_multiproc_dir: Optional[str] = None


def load_settings(env: Mapping[str, str] | None = None) -> AppSettings:
    """Build AppSettings from ``env`` (defaulting to ``os.environ``) without global caching."""
    source = os.environ if env is None else env
    raw_env = (
        (_env_str(source, "APP_ENV") or _env_str(source, "ENVIRONMENT") or "development")
        .lower()
    )
    return AppSettings(
        app_env=raw_env,
        production=raw_env in {"production", "prod"},
        solana_order_ttl_seconds=_env_bounded_int(
            source, "SOLANA_ORDER_TTL_SECONDS", 120, minimum=1
        ),
        execution_audit_enabled=_env_bool(source, "EXECUTION_AUDIT_ENABLED", False),
        price_alert_monitor_enabled=_env_bool(
            source, "PRICE_ALERT_MONITOR_ENABLED", False
        ),
        api_threadpool_workers=_env_bounded_int(
            source, "API_THREADPOOL_WORKERS", 32, minimum=4, maximum=256
        ),
        trading_tool_max_concurrency=_env_bounded_int(
            source, "TRADING_TOOL_MAX_CONCURRENCY", 32, minimum=4, maximum=256
        ),
        wallet_auth_nonce_ttl_minutes=_env_bounded_int(
            source, "WALLET_AUTH_NONCE_TTL_MINUTES", 10, minimum=1
        ),
        wallet_auth_session_ttl_days=_env_bounded_int(
            source, "WALLET_AUTH_SESSION_TTL_DAYS", 7, minimum=1
        ),
        wallet_auth_idle_ttl_minutes=_env_bounded_int(
            source, "WALLET_AUTH_IDLE_TTL_MINUTES", 60, minimum=1
        ),
        wallet_auth_touch_interval_seconds=_env_bounded_int(
            source, "WALLET_AUTH_TOUCH_INTERVAL_SECONDS", 300, minimum=0
        ),
        wallet_auth_app_name=(
            _env_str(source, "WALLET_AUTH_APP_NAME", "Noa") or "Noa"
        ),
        wallet_auth_statement=(
            _env_str(
                source,
                "WALLET_AUTH_STATEMENT",
                "Sign in to Noa. This request does not trigger a blockchain transaction or gas fee.",
            )
            or "Sign in to Noa. This request does not trigger a blockchain transaction or gas fee."
        ),
        worker_heartbeat_path=_env_optional_str(source, "WORKER_HEARTBEAT_PATH"),
        chat_turn_redis_url=_env_optional_str(source, "CHAT_TURN_REDIS_URL"),
        prometheus_multiproc_dir=_env_optional_str(
            source, "PROMETHEUS_MULTIPROC_DIR"
        ),
    )
