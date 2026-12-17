#!/usr/bin/env python3
"""Fail-fast production preflight for Noa deployment configuration.

No secret values are printed.  The controlled-beta profile permits trading to
remain disabled; public-trading additionally requires every execution stage,
dedicated upstream credentials and an explicit license review acknowledgement.
"""

from __future__ import annotations

import argparse
import ipaddress
import math
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from dotenv import dotenv_values

from hello_agents.api.configuration import configured_llm_provider_for_url
from hello_agents.solana_trading.capabilities import (
    SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE,
)
from hello_agents.solana_trading.rust_accelerator import (
    NATIVE_RUST_AVAILABLE,
)


TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off", ""}
PLACEHOLDER_MARKERS = ("replace-me", "your-", "example", "changeme", "todo")
PUBLIC_SOLANA_HOSTS = {"api.mainnet-beta.solana.com", "api.devnet.solana.com"}
_RPC_SECRET_QUERY_KEYS = frozenset(
    {"api-key", "apikey", "api_key", "key", "token", "access_token", "secret", "auth"}
)
EXECUTION_STAGE_FLAGS = (
    "SOLANA_TRADE_PIPELINE_V2",
    "SOLANA_PREPARE_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)
_MAILTO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _enabled(config: dict[str, str], name: str, default: bool = False) -> bool:
    raw = config.get(name, "1" if default else "0").strip().lower()
    if raw not in TRUE_VALUES | FALSE_VALUES:
        raise ValueError(f"{name} 必须是明确的布尔值")
    return raw in TRUE_VALUES


def _present_secret(config: dict[str, str], name: str) -> bool:
    value = config.get(name, "").strip()
    lowered = value.lower()
    return len(value) >= 12 and not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _https_origin(value: str) -> bool:
    if not value or value != value.strip() or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and "*" not in parsed.hostname
        and not parsed.username
        and not parsed.password
        and not parsed.path.rstrip("/")
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )


def _vapid_subject(value: str) -> bool:
    if not value or value != value.strip() or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme == "mailto":
        return bool(
            not parsed.netloc
            and _MAILTO_RE.fullmatch(parsed.path)
            and not parsed.params
            and not parsed.query
            and not parsed.fragment
        )
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and "*" not in parsed.hostname
        and not parsed.username
        and not parsed.password
        and not parsed.params
        and not parsed.fragment
    )


def _validate_trusted_proxy_cidrs(value: str) -> list[str]:
    errors: list[str] = []
    entries = [item.strip() for item in value.split(",") if item.strip()]
    if not entries:
        return ["TRUSTED_PROXY_CIDRS 必须包含至少一个有效 CIDR"]
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            errors.append(f"TRUSTED_PROXY_CIDRS 包含无效 CIDR: {entry}")
            continue
        if network.prefixlen == 0:
            errors.append("TRUSTED_PROXY_CIDRS 不得信任 0.0.0.0/0 或 ::/0")
    return errors


def _validate_trusted_hosts(value: str, origin: str) -> list[str]:
    """Validate the exact Host allowlist required by the production app.

    Keep this independent from ``hello_agents.api.app`` so the deployment
    preflight remains side-effect free and can run before application startup.
    """

    entries = [item.strip().lower() for item in value.split(",") if item.strip()]
    if not entries:
        return ["TRUSTED_HOSTS 必须包含至少一个精确主机名"]

    errors: list[str] = []
    for host in entries:
        if (
            "*" in host
            or "://" in host
            or "/" in host
            or "@" in host
            or ":" in host
            or host.endswith(".")
            or any(char.isspace() for char in host)
        ):
            errors.append("TRUSTED_HOSTS 只能包含逗号分隔的精确主机名或 IPv4 地址")
            continue
        try:
            ipaddress.ip_address(host)
        except ValueError:
            labels = host.split(".")
            if any(
                not label
                or len(label) > 63
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                for label in labels
            ):
                errors.append("TRUSTED_HOSTS 包含无效主机名")

    if errors:
        return list(dict.fromkeys(errors))

    has_non_loopback = False
    for host in entries:
        if host == "localhost":
            continue
        try:
            if ipaddress.ip_address(host).is_loopback:
                continue
        except ValueError:
            pass
        has_non_loopback = True
        break
    if not has_non_loopback:
        errors.append("生产环境 TRUSTED_HOSTS 必须包含实际对外服务主机名")

    origin_hostname = (urlparse(origin).hostname or "").lower()
    if origin_hostname and origin_hostname not in entries:
        errors.append("TRUSTED_HOSTS 必须包含 APP_ORIGIN 的主机名")
    return errors


def _positive_finite(config: dict[str, str], name: str, maximum: float) -> bool:
    try:
        value = float(config.get(name, ""))
    except (TypeError, ValueError):
        return False
    return math.isfinite(value) and 0 < value <= maximum


def validate(
    config: dict[str, str],
    profile: str,
    *,
    semantic_validation_available: bool = SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE,
    native_rust_available: bool | None = None,
) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if config.get("APP_ENV", "").strip().lower() not in {"production", "prod"}:
        errors.append("APP_ENV 必须为 production")
    origin = config.get("APP_ORIGIN", "").strip()
    if not _https_origin(origin):
        errors.append("APP_ORIGIN 必须是无路径、无凭证的明确 HTTPS origin")
    errors.extend(_validate_trusted_hosts(config.get("TRUSTED_HOSTS", ""), origin))
    allowed_origins = {
        item.strip() for item in config.get("WALLET_AUTH_ALLOWED_ORIGINS", origin).split(",") if item.strip()
    }
    if not allowed_origins or origin not in allowed_origins or any(
        not _https_origin(item) for item in allowed_origins
    ):
        errors.append("WALLET_AUTH_ALLOWED_ORIGINS 必须只含 HTTPS origin 且包含 APP_ORIGIN")
    cors_origins = {
        item.strip() for item in config.get("TRADING_CORS_ORIGINS", "").split(",") if item.strip()
    }
    if not cors_origins or origin not in cors_origins or any(
        not _https_origin(item) for item in cors_origins
    ):
        errors.append("TRADING_CORS_ORIGINS 必须只含 HTTPS origin 且包含 APP_ORIGIN")

    trusted_proxy_cidrs = config.get("TRUSTED_PROXY_CIDRS", "").strip()
    if not trusted_proxy_cidrs:
        warnings.append("TRUSTED_PROXY_CIDRS 未配置；仅适用于 API 不接收代理客户端地址的部署")
    else:
        errors.extend(_validate_trusted_proxy_cidrs(trusted_proxy_cidrs))

    try:
        if not _enabled(config, "WALLET_AUTH_COOKIE_SECURE", True):
            errors.append("WALLET_AUTH_COOKIE_SECURE 必须开启")
        if _enabled(config, "WALLET_AUTH_EXPOSE_BEARER_TOKEN", False):
            errors.append("生产环境不得向浏览器暴露 Bearer Token")
        if _enabled(config, "TRADING_DEV_AUTH_BYPASS_SIGNATURE", False):
            errors.append("生产环境不得启用签名旁路")
        price_alert_monitor_enabled = _enabled(config, "PRICE_ALERT_MONITOR_ENABLED", False)
    except ValueError as exc:
        errors.append(str(exc))
        price_alert_monitor_enabled = False

    if price_alert_monitor_enabled:
        if not _present_secret(config, "WEB_PUSH_VAPID_PRIVATE_KEY"):
            errors.append("启用价格提醒监控时必须配置非占位的 WEB_PUSH_VAPID_PRIVATE_KEY")
        if not _present_secret(config, "WEB_PUSH_VAPID_PUBLIC_KEY"):
            errors.append("启用价格提醒监控时必须配置非占位的 WEB_PUSH_VAPID_PUBLIC_KEY")
        if not _vapid_subject(config.get("WEB_PUSH_VAPID_SUBJECT", "").strip()):
            errors.append("启用价格提醒监控时 WEB_PUSH_VAPID_SUBJECT 必须是有效 mailto 或 HTTPS 地址")

    redis_url = config.get("RATE_LIMIT_REDIS_URL", "").strip()
    if not redis_url.startswith(("redis://", "rediss://")):
        errors.append("RATE_LIMIT_REDIS_URL 必须配置 Redis")
    turn_redis_url = config.get("CHAT_TURN_REDIS_URL", "").strip()
    if turn_redis_url and not turn_redis_url.startswith(("redis://", "rediss://")):
        errors.append("CHAT_TURN_REDIS_URL 若配置必须使用 redis:// 或 rediss://")

    db_url = config.get("DATABASE_URL", "").strip().lower()
    uses_pg = (
        db_url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://"))
        or bool(config.get("POSTGRES_PASSWORD", "").strip())
        or bool(config.get("PG_POOL_MAX_SIZE", "").strip())
        or bool(config.get("WORKER_PG_POOL_MAX_SIZE", "").strip())
    )
    if uses_pg:
        pool_specs = (
            ("UVICORN_WORKERS", 1),
            ("PG_POOL_MAX_SIZE", 12),
            ("WORKER_PG_POOL_MAX_SIZE", 6),
            ("PG_MAX_CONNECTIONS_BUDGET", 90),
        )
        parsed_pool: dict[str, int] = {}
        for var_name, default_val in pool_specs:
            raw_val = config.get(var_name, "").strip()
            if not raw_val:
                parsed_pool[var_name] = default_val
                continue
            try:
                int_val = int(raw_val)
            except ValueError:
                errors.append(f"{var_name} 必须是正整数")
                continue
            if int_val <= 0:
                errors.append(f"{var_name} 必须是正整数")
                continue
            parsed_pool[var_name] = int_val
        if len(parsed_pool) == len(pool_specs):
            required_conns = (
                parsed_pool["UVICORN_WORKERS"] * parsed_pool["PG_POOL_MAX_SIZE"]
                + parsed_pool["WORKER_PG_POOL_MAX_SIZE"]
            )
            budget = parsed_pool["PG_MAX_CONNECTIONS_BUDGET"]
            if required_conns > budget:
                errors.append(
                    f"PostgreSQL 连接池总配额超限：{required_conns} > {budget} "
                    f"(UVICORN_WORKERS={parsed_pool['UVICORN_WORKERS']} * "
                    f"PG_POOL_MAX_SIZE={parsed_pool['PG_POOL_MAX_SIZE']} + "
                    f"WORKER_PG_POOL_MAX_SIZE={parsed_pool['WORKER_PG_POOL_MAX_SIZE']})"
                )
    llm_url_raw = config.get("LLM_BASE_URL", "")
    llm_url = urlparse(llm_url_raw)
    if llm_url.scheme != "https" or not llm_url.hostname:
        errors.append("LLM_BASE_URL 必须是 HTTPS 地址")
    provider_label, preferred_key, llm_key_names = configured_llm_provider_for_url(
        llm_url_raw
    )
    if not any(_present_secret(config, name) for name in llm_key_names):
        errors.append(
            f"必须配置一个非占位的 LLM API key（{preferred_key}，{provider_label}）"
        )

    rpc = urlparse(config.get("SOLANA_RPC_URL", ""))
    if rpc.scheme != "https" or not rpc.hostname:
        errors.append("SOLANA_RPC_URL 必须是 HTTPS 地址")
    elif rpc.hostname in PUBLIC_SOLANA_HOSTS:
        errors.append("生产环境必须使用有配额的专用 Solana RPC，不能使用公共节点")

    frontend_rpc_raw = config.get("VITE_SOLANA_RPC_URL", "").strip()
    if frontend_rpc_raw:
        frontend_rpc = urlparse(frontend_rpc_raw)
        frontend_rpc_err = False
        if frontend_rpc.scheme != "https" or not frontend_rpc.hostname:
            errors.append("VITE_SOLANA_RPC_URL 必须是 HTTPS 地址（推荐留空以走后端 /api/trading/solana/rpc 代理）")
            frontend_rpc_err = True
        if frontend_rpc.hostname in PUBLIC_SOLANA_HOSTS:
            errors.append("VITE_SOLANA_RPC_URL 禁止使用 Solana 公共 RPC（请留空走后端代理）")
            frontend_rpc_err = True
        if (
            frontend_rpc.username
            or frontend_rpc.password
            or any(k.lower() in _RPC_SECRET_QUERY_KEYS for k, _v in parse_qsl(frontend_rpc.query, keep_blank_values=True))
        ):
            errors.append("VITE_SOLANA_RPC_URL 不得包含凭证或 API Key 查询参数（会被打包进前端静态产物）")
            frontend_rpc_err = True
        if frontend_rpc_raw == config.get("SOLANA_RPC_URL", "").strip():
            errors.append("VITE_SOLANA_RPC_URL 不得直接复用后端 SOLANA_RPC_URL，请留空以使用后端受限 RPC 代理")
            frontend_rpc_err = True
        if not frontend_rpc_err:
            warnings.append(
                "已配置独立 VITE_SOLANA_RPC_URL；请确认该端点已启用严格的 Origin/Referer 白名单与前端配额限制，或留空改用后端 /api/trading/solana/rpc 代理"
            )

    if not _positive_finite(config, "SOLANA_MAX_ORDER_USD", 1000):
        errors.append("SOLANA_MAX_ORDER_USD 必须是 0 到 1000 的有限数")
    if not _positive_finite(config, "SOLANA_MAX_PRICE_IMPACT_PCT", 5):
        errors.append("SOLANA_MAX_PRICE_IMPACT_PCT 必须是 0 到 5 的有限数")

    try:
        trading_enabled = _enabled(config, "SOLANA_TRADING_ENABLED", False)
    except ValueError as exc:
        errors.append(str(exc))
        trading_enabled = False

    execution_stages: dict[str, bool] = {}
    for flag in EXECUTION_STAGE_FLAGS:
        try:
            execution_stages[flag] = _enabled(config, flag, False)
        except ValueError as exc:
            errors.append(str(exc))
            execution_stages[flag] = False

    enabled_stages = [
        flag
        for flag, enabled in execution_stages.items()
        if enabled and flag != "SOLANA_RECONCILE_ENABLED"
    ]
    if not trading_enabled and enabled_stages:
        errors.append(
            "SOLANA_TRADING_ENABLED 关闭时不得开启阶段开关: " + ", ".join(enabled_stages)
        )
    if trading_enabled and not _present_secret(config, "JUPITER_API_KEY"):
        errors.append("启用 SOLANA_TRADING_ENABLED 时必须配置非占位的 JUPITER_API_KEY")
    semantic_error = "交易提交暂不可用：独立交易指令语义校验尚未完成"
    if execution_stages.get("SOLANA_SUBMIT_ENABLED") and not semantic_validation_available:
        errors.append(semantic_error)

    try:
        require_rust = _enabled(config, "REQUIRE_NATIVE_RUST", True)
    except ValueError as exc:
        errors.append(str(exc))
        require_rust = True
    if not require_rust:
        if profile == "public-trading" or execution_stages.get("SOLANA_SUBMIT_ENABLED"):
            errors.append("生产交易必须启用 REQUIRE_NATIVE_RUST=1，禁止静默退回纯 Python 校验器")
        else:
            warnings.append("REQUIRE_NATIVE_RUST 未开启；建议在生产容器启用 REQUIRE_NATIVE_RUST=1 以强制原生 Rust 校验器")
    elif native_rust_available is False:
        errors.append("REQUIRE_NATIVE_RUST=1 已启用，但当前环境未安装原生 Rust 校验器 noa_tx_verifier")

    referral_account = config.get("TOKENLYFY_REFERRAL_ACCOUNT", "").strip()
    raw_referral_bps = config.get("TOKENLYFY_REFERRAL_FEE_BPS", "").strip()
    try:
        referral_bps = int(raw_referral_bps) if raw_referral_bps else 0
    except ValueError:
        referral_bps = -1
    if referral_account or referral_bps != 0:
        errors.append(
            "已配置 TOKENLYFY_REFERRAL_ACCOUNT 或 TOKENLYFY_REFERRAL_FEE_BPS，但当前交易策略尚不支持 referral_fee 订单"
        )

    try:
        from hello_agents.trading.fact_registry import load_fact_registry

        registry = load_fact_registry()
        if any(
            registry.validate_reference(fact.id).status == "stale"
            for fact in registry.facts
        ):
            warnings.append(
                "官方协议事实库存在已超过复核截止日的条目，请尽快核验更新（solana_facts.v1.json）"
            )
    except Exception as exc:
        warnings.append(f"无法校验官方协议事实库有效期（{type(exc).__name__}）")

    if profile == "controlled-beta":
        if trading_enabled:
            warnings.append("受控内测配置已开启真实交易；建议先保持熔断并完成小额主网验收")
    else:
        if not trading_enabled:
            errors.append("public-trading 要求显式开启 SOLANA_TRADING_ENABLED")
        for flag in EXECUTION_STAGE_FLAGS:
            if not execution_stages.get(flag):
                errors.append(f"public-trading 要求开启 {flag}")
        if not _present_secret(config, "JUPITER_API_KEY") and not any(
            "JUPITER_API_KEY" in error for error in errors
        ):
            errors.append("public-trading 必须配置非占位的 JUPITER_API_KEY")
        if not semantic_validation_available and semantic_error not in errors:
            errors.append(semantic_error)
        try:
            if not _enabled(config, "PRODUCTION_LICENSE_APPROVED", False):
                errors.append("商业/公开发布前必须完成许可证审查并设置 PRODUCTION_LICENSE_APPROVED=1")
        except ValueError as exc:
            errors.append(str(exc))

    return errors, warnings


def _load_config(env_file: Path | None) -> dict[str, str]:
    values: dict[str, str] = {}
    if env_file:
        if not env_file.is_file():
            raise FileNotFoundError(env_file)
        values.update({key: value or "" for key, value in dotenv_values(env_file).items()})
    values.update(os.environ)
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument(
        "--profile",
        choices=("controlled-beta", "public-trading"),
        default="controlled-beta",
    )
    parser.add_argument(
        "--check-runtime-rust",
        action="store_true",
        help="Verify the compiled noa_tx_verifier extension in the current Python runtime.",
    )
    args = parser.parse_args()
    check_runtime_rust = args.check_runtime_rust or (
        os.getenv("REQUIRE_NATIVE_RUST", "").strip().lower() in TRUE_VALUES
    )
    try:
        errors, warnings = validate(
            _load_config(args.env_file),
            args.profile,
            native_rust_available=NATIVE_RUST_AVAILABLE if check_runtime_rust else None,
        )
    except OSError as exc:
        print(f"[FAIL] 无法读取配置文件: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"[WARN] {warning}")
    for error in errors:
        print(f"[FAIL] {error}", file=sys.stderr)
    if errors:
        print(f"preflight failed: {len(errors)} error(s)", file=sys.stderr)
        return 1
    print(f"preflight passed: {args.profile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
