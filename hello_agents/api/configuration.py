"""Startup configuration checks, origin policies and model connectivity."""

from __future__ import annotations
import ipaddress
import logging
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from hello_agents.core.providers import (
    configured_llm_provider_for_url as _core_configured_llm_provider_for_url,
)
from hello_agents.infrastructure.http_client import get_async_http_client, http_get
import hello_agents.solana_trading.capabilities as solana_trading_capabilities_module
import hello_agents.solana_trading.rust_accelerator as rust_accelerator_module
from .executors import run_in_external_io

logger = logging.getLogger(__name__)


LOCAL_DEV_SIGNATURE = "__local_dev_bypass__"
_LLM_KEY_PLACEHOLDERS = {
    "your-api-key-here",
    "your-deepseek-api-key",
    "your-dashscope-api-key",
    "your-gemini-api-key",
    "replace-me",
}


def _cors_origins() -> List[str]:
    raw = os.getenv(
        "TRADING_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )
    return [o.strip() for o in raw.split(",") if o.strip()]


def _wallet_auth_origins() -> List[str]:
    raw = os.getenv("WALLET_AUTH_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return _cors_origins()
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _trusted_hosts(*, production: bool) -> List[str]:
    """Return the exact Host header allowlist used by TrustedHostMiddleware.

    Development keeps Starlette's permissive default unless the operator opts
    into an allowlist. Production must provide explicit, non-wildcard hosts and
    at least one non-loopback entry; otherwise a typo could either expose Host
    header attacks or make an apparently healthy deployment unreachable.
    """

    raw = (os.getenv("TRUSTED_HOSTS") or "").strip()
    if not raw:
        if production:
            raise RuntimeError("生产环境必须显式配置非通配的 TRUSTED_HOSTS")
        return ["*"]

    hosts: List[str] = []
    for item in raw.split(","):
        host = item.strip().lower()
        if not host:
            continue
        if host == "*" and not production:
            return ["*"]
        if (
            "*" in host
            or "://" in host
            or "/" in host
            or "@" in host
            or ":" in host
            or host.endswith(".")
            or any(char.isspace() for char in host)
        ):
            raise RuntimeError("TRUSTED_HOSTS 只能包含逗号分隔的精确主机名或 IPv4 地址")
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
                raise RuntimeError("TRUSTED_HOSTS 包含无效主机名")
        if host not in hosts:
            hosts.append(host)

    if not hosts:
        raise RuntimeError("TRUSTED_HOSTS 必须包含至少一个精确主机名")
    if production:
        has_non_loopback = False
        for host in hosts:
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
            raise RuntimeError("生产环境 TRUSTED_HOSTS 必须包含实际对外服务主机名")
    return hosts


def _is_safe_https_origin(origin: str) -> bool:
    """Accept only a literal HTTPS origin, never a URL with credentials/path."""
    try:
        parsed = urlparse(origin.strip())
    except ValueError:
        return False
    return bool(
        parsed.scheme == "https"
        and parsed.hostname
        and not parsed.username
        and not parsed.password
        and not parsed.path.rstrip("/")
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )


def _allow_local_dev_auth_bypass(req: Any, signature: str) -> bool:
    """Only allow signature bypass for direct loopback local development runs."""
    environment = (
        (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development")
        .strip()
        .lower()
    )
    if environment in {"production", "prod"}:
        return False
    enabled = os.getenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0").lower() in (
        "1",
        "true",
        "yes",
    )
    if not enabled or signature != LOCAL_DEV_SIGNATURE:
        return False
    client_host = getattr(getattr(req, "client", None), "host", "")
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        return False
    headers = getattr(req, "headers", None) or {}
    for proxy_header in ("x-forwarded-for", "x-real-ip", "forwarded"):
        raw = str(headers.get(proxy_header) or "").strip()
        if not raw:
            continue
        first = raw.split(",", 1)[0].strip()
        if first not in ("127.0.0.1", "::1", "localhost"):
            return False
    return True


_VAPID_MAILTO_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SECRET_PLACEHOLDER_MARKERS = ("replace-me", "your-", "example", "changeme", "todo")


def _is_production_env() -> bool:
    environment = (
        (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development")
        .strip()
        .lower()
    )
    return environment in {"production", "prod"}


def _is_present_secret(value: str) -> bool:
    cleaned = value.strip()
    lowered = cleaned.lower()
    return len(cleaned) >= 12 and not any(
        marker in lowered for marker in _SECRET_PLACEHOLDER_MARKERS
    )


def _is_valid_vapid_subject(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return False
    try:
        parsed = urlparse(cleaned)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme == "mailto":
        return bool(
            not parsed.netloc
            and _VAPID_MAILTO_RE.fullmatch(parsed.path)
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


def _assert_native_rust_config() -> None:
    true_values = {"1", "true", "yes", "on"}
    false_values = {"0", "false", "no", "off"}
    raw_require_rust = os.getenv("REQUIRE_NATIVE_RUST")
    if raw_require_rust is not None and raw_require_rust.strip() != "":
        norm_require_rust = raw_require_rust.strip().lower()
        if norm_require_rust not in true_values | false_values:
            raise RuntimeError("REQUIRE_NATIVE_RUST 必须是 0 或 1")
        require_rust = norm_require_rust in true_values
    else:
        require_rust = _is_production_env()
    if require_rust and not rust_accelerator_module.NATIVE_RUST_AVAILABLE:
        raise RuntimeError("原生 Rust 校验器 noa_tx_verifier 未安装或加载失败，拒绝启动")


def assert_common_production_config() -> None:
    """Validate infrastructure and trade-safety invariants shared by API and worker."""
    _assert_native_rust_config()

    if not _is_production_env():
        return

    true_values = {"1", "true", "yes", "on"}
    false_values = {"0", "false", "no", "off"}

    rpc = urlparse((os.getenv("SOLANA_RPC_URL") or "").strip())
    if rpc.scheme != "https" or not rpc.hostname:
        raise RuntimeError("生产环境 SOLANA_RPC_URL 必须是明确的 HTTPS 专用 RPC")
    if rpc.hostname in {"api.mainnet-beta.solana.com", "api.devnet.solana.com"}:
        raise RuntimeError("生产环境禁止使用无配额保证的 Solana 公共 RPC")

    switches: Dict[str, bool] = {}
    for name in (
        "SOLANA_TRADING_ENABLED",
        "SOLANA_TRADE_PIPELINE_V2",
        "SOLANA_PREPARE_ENABLED",
        "SOLANA_SUBMIT_ENABLED",
        "SOLANA_RECONCILE_ENABLED",
    ):
        raw = (os.getenv(name) or "").strip().lower()
        if raw not in true_values | false_values:
            raise RuntimeError(f"生产环境必须显式配置交易开关 {name}=0 或 1")
        switches[name] = raw in true_values
    if switches["SOLANA_TRADING_ENABLED"]:
        jupiter_key = (os.getenv("JUPITER_API_KEY") or "").strip().lower()
        if len(jupiter_key) < 12 or any(
            marker in jupiter_key
            for marker in ("replace-me", "your-", "example", "changeme")
        ):
            raise RuntimeError("启用生产交易前必须配置有效的 JUPITER_API_KEY")
    if (
        switches["SOLANA_SUBMIT_ENABLED"]
        and not solana_trading_capabilities_module.SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE
    ):
        raise RuntimeError("生产交易提交暂不可用：独立交易指令语义校验尚未完成")
    if switches["SOLANA_SUBMIT_ENABLED"] and not rust_accelerator_module.NATIVE_RUST_AVAILABLE:
        raise RuntimeError(
            "生产交易提交必须启用原生 Rust 校验器 noa_tx_verifier（禁止设置 REQUIRE_NATIVE_RUST=0）"
        )


def assert_api_production_config() -> None:
    """Validate HTTP API + LLM + shared production safety constraints."""
    _assert_native_rust_config()
    if not _is_production_env():
        return
    assert_common_production_config()
    if os.getenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0").lower() in {
        "1",
        "true",
        "yes",
    }:
        raise RuntimeError("生产环境禁止启用 TRADING_DEV_AUTH_BYPASS_SIGNATURE")
    origins = _wallet_auth_origins()
    if not origins or any(not _is_safe_https_origin(origin) for origin in origins):
        raise RuntimeError(
            "生产环境 WALLET_AUTH_ALLOWED_ORIGINS 必须是明确的 HTTPS origin"
        )
    cors_origins = _cors_origins()
    if not cors_origins or any(
        not _is_safe_https_origin(origin) for origin in cors_origins
    ):
        raise RuntimeError(
            "生产环境 TRADING_CORS_ORIGINS 必须只包含明确的 HTTPS origin"
        )
    if os.getenv("WALLET_AUTH_COOKIE_SECURE", "auto").strip().lower() in {
        "0",
        "false",
        "no",
    }:
        raise RuntimeError("生产环境禁止关闭 Secure 会话 Cookie")
    if os.getenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0").strip().lower() in {
        "1",
        "true",
        "yes",
    }:
        raise RuntimeError("生产环境禁止向浏览器暴露 Bearer Token")
    _trusted_hosts(production=True)

    llm_base = urlparse((os.getenv("LLM_BASE_URL") or "").strip())
    if llm_base.scheme != "https" or not llm_base.hostname:
        raise RuntimeError("生产环境 LLM_BASE_URL 必须是明确的 HTTPS 地址")
    provider, preferred_key, key_names = _configured_llm_provider()
    key = next(
        (
            (os.getenv(name) or "").strip()
            for name in key_names
            if (os.getenv(name) or "").strip()
        ),
        "",
    )
    if not key or key.lower() in _LLM_KEY_PLACEHOLDERS:
        raise RuntimeError(f"生产环境必须配置有效的 {preferred_key}（{provider}）")


def assert_worker_production_config() -> None:
    """Validate background worker production constraints without requiring HTTP/LLM vars."""
    _assert_native_rust_config()
    if not _is_production_env():
        return
    assert_common_production_config()
    monitor_enabled = (
        os.getenv("PRICE_ALERT_MONITOR_ENABLED", "0").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    if monitor_enabled:
        if not _is_present_secret(os.getenv("WEB_PUSH_VAPID_PRIVATE_KEY") or ""):
            raise RuntimeError("启用价格提醒监控时必须配置有效的 WEB_PUSH_VAPID_PRIVATE_KEY")
        if not _is_present_secret(os.getenv("WEB_PUSH_VAPID_PUBLIC_KEY") or ""):
            raise RuntimeError("启用价格提醒监控时必须配置有效的 WEB_PUSH_VAPID_PUBLIC_KEY")
        if not _is_valid_vapid_subject(os.getenv("WEB_PUSH_VAPID_SUBJECT") or ""):
            raise RuntimeError(
                "启用价格提醒监控时 WEB_PUSH_VAPID_SUBJECT 必须是有效的 mailto 或 HTTPS 地址"
            )


def _assert_safe_production_config() -> None:
    """Backward-compatible API production configuration guard."""
    assert_api_production_config()


def configured_llm_provider_for_url(
    base_url: str | None,
) -> tuple[str, str, tuple[str, ...]]:
    """Return provider label, preferred key name and key lookup order for a base URL."""
    return _core_configured_llm_provider_for_url(base_url)


def _configured_llm_provider() -> tuple[str, str, tuple[str, ...]]:
    """Return the configured provider label, preferred key name and key lookup order."""
    return configured_llm_provider_for_url(os.getenv("LLM_BASE_URL"))


def _iter_exception_chain(exc: BaseException, *, limit: int = 4) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    curr: BaseException | None = exc
    while curr is not None and id(curr) not in seen and len(chain) < limit:
        chain.append(curr)
        seen.add(id(curr))
        curr = curr.__cause__ if curr.__cause__ is not None else curr.__context__
    return chain


def _is_auth_error(chain: list[BaseException]) -> bool:
    for item in chain:
        status_code = getattr(item, "status_code", None)
        if status_code in {401, 403}:
            return True
        low = str(item).lower()
        if (
            "authentication fails" in low
            or "authentication failed" in low
            or "invalid api key" in low
            or "incorrect api key" in low
            or "api key not valid" in low
            or "api_key_invalid" in low
            or "api key expired" in low
            or "permission_denied" in low
            or "permission denied" in low
            or "reported as leaked" in low
            or ("api key" in low and "invalid" in low)
            or ("401" in low and ("auth" in low or "invalid" in low or "unauthorized" in low))
            or (
                "403" in low
                and any(
                    marker in low
                    for marker in ("forbidden", "permission", "denied", "api key", "leaked")
                )
            )
        ):
            return True
    return False


def _is_billing_or_quota_error(
    chain: list[BaseException], *, include_rate_limit: bool
) -> bool:
    for item in chain:
        status_code = getattr(item, "status_code", None)
        if status_code == 402 or (include_rate_limit and status_code == 429):
            return True
        low = str(item).lower()
        if (
            "payment_required" in low
            or "payment required" in low
            or "402" in low
            or "failed_precondition" in low
            or "billing" in low
            or (
                "insufficient" in low
                and ("quota" in low or "balance" in low or "credit" in low)
            )
        ):
            return True
        if include_rate_limit and (
            "quota or rate limit" in low
            or "resource_exhausted" in low
            or "429" in low
        ):
            return True
    return False


def classify_llm_runtime_readiness_error(exc: BaseException) -> Optional[str]:
    """Return a sanitized readiness error only for persistent auth/billing failures."""
    chain = _iter_exception_chain(exc)
    if _is_auth_error(chain) or _is_billing_or_quota_error(chain, include_rate_limit=False):
        return _friendly_llm_error(exc)
    return None


def _friendly_llm_error(exc: BaseException) -> str:
    """Map provider auth/billing failures to an actionable Chinese message."""
    chain = _iter_exception_chain(exc)
    provider, preferred_key, _ = _configured_llm_provider()
    if _is_auth_error(chain):
        return (
            f"{provider} API Key 无效或已过期。请在项目根目录 .env 更新 "
            f"{preferred_key} 后重启后端，再重试对话。"
        )
    if _is_billing_or_quota_error(chain, include_rate_limit=True):
        return f"{provider}账户账单未启用、余额不足或配额不足，请检查计费与额度后再试。"
    if provider.endswith("服务"):
        return f"{provider}暂时不可用，请稍后重试。"
    return f"{provider}服务暂时不可用，请稍后重试。"


def _resolve_llm_probe_target() -> tuple[str, str, str, Optional[str]]:
    provider, preferred_key, key_names = _configured_llm_provider()
    key = next(
        (
            (os.getenv(name) or "").strip()
            for name in key_names
            if (os.getenv(name) or "").strip()
        ),
        "",
    )
    if not key or key.lower() in _LLM_KEY_PLACEHOLDERS:
        return provider, "", "", f"{preferred_key} 未配置或仍为占位符（{provider}）"
    base = (os.getenv("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    return provider, key, base, None


def _interpret_llm_probe_response(status_code: int, text: str, provider: str) -> Optional[str]:
    if status_code == 401:
        return _friendly_llm_error(
            Exception(text or "401 authentication failed, api key invalid")
        )
    if status_code == 403:
        return _friendly_llm_error(
            Exception(text or "403 permission_denied, api key invalid")
        )
    if status_code == 402:
        return _friendly_llm_error(
            Exception(text or "402 payment_required")
        )
    if status_code == 400:
        body_low = (text or "").lower()
        if any(
            marker in body_low
            for marker in ("api key", "api_key", "failed_precondition", "billing")
        ):
            return _friendly_llm_error(Exception(text))
        return f"{provider}模型服务探测失败（HTTP 400）"
    if status_code >= 400:
        return f"{provider}模型服务探测失败（HTTP {status_code}）"
    return None


def _probe_llm_api_key() -> Optional[str]:
    """
    Lightweight startup check against the configured OpenAI-compatible provider.
    Note: GET /models verifies reachability and key syntax/existence only;
    billing/tier failures may surface on live inference and are tracked separately.
    Returns an error string if the key is missing/rejected; None if OK or skipped.
    """
    provider, key, base, config_error = _resolve_llm_probe_target()
    if config_error is not None:
        return config_error
    try:
        resp = http_get(
            f"{base}/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=8,
        )
        return _interpret_llm_probe_response(resp.status_code, resp.text or "", provider)
    except Exception:
        return f"{provider}模型服务探测请求失败"


_DEFAULT_PROBE_LLM_API_KEY = _probe_llm_api_key


async def _probe_llm_api_key_async() -> Optional[str]:
    """Async variant of ``_probe_llm_api_key`` that keeps monkeypatched sync probes working."""
    if _probe_llm_api_key is not _DEFAULT_PROBE_LLM_API_KEY:
        return await run_in_external_io(_probe_llm_api_key)
    provider, key, base, config_error = _resolve_llm_probe_target()
    if config_error is not None:
        return config_error
    try:
        resp = await get_async_http_client().get(
            f"{base}/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=8,
        )
        return _interpret_llm_probe_response(resp.status_code, resp.text or "", provider)
    except Exception:
        return f"{provider}模型服务探测请求失败"
