"""Solana price alerts: Jupiter Price V3 polling and Web Push delivery."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlsplit

import requests

from hello_agents.infrastructure.http_client import get_async_http_client, http_get
from .executors import run_in_external_io
from .trading_storage import TradingStorage

logger = logging.getLogger(__name__)
SOLANA_MINT_RE = __import__("re").compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

_TRUE_VALUES = {"1", "true", "yes", "on"}
_PRODUCTION_ENVIRONMENTS = {"production", "prod"}
PUSH_ENDPOINT_MAX_LENGTH = 2048
PUSH_P256DH_MAX_LENGTH = 256
PUSH_AUTH_MAX_LENGTH = 128
_DEFAULT_PUSH_HOSTS = frozenset(
    {
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "push.services.mozilla.com",
        "web.push.apple.com",
    }
)
_DEFAULT_PUSH_HOST_SUFFIXES = (".notify.windows.com",)
_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")
_DNS_NAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


class _NoRedirectSession(requests.Session):
    """Prevent an allowlisted push host from redirecting to another network target."""

    def request(self, method: str, url: str, **kwargs: Any):  # type: ignore[override]
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)


class PushSubscriptionProblem(ValueError):
    """A stable, user-safe Web Push subscription validation failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _is_production() -> bool:
    value = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()
    return value in _PRODUCTION_ENVIRONMENTS


def price_alert_monitor_enabled() -> bool:
    """Price polling is opt-in; an omitted switch is always fail-closed."""

    return (os.getenv("PRICE_ALERT_MONITOR_ENABLED") or "").strip().lower() in _TRUE_VALUES


def push_subscription_limit() -> int:
    try:
        configured = int(os.getenv("WEB_PUSH_MAX_SUBSCRIPTIONS_PER_USER", "10"))
    except (TypeError, ValueError):
        configured = 10
    return max(1, min(configured, 100))


def _decode_base64url(value: str) -> bytes:
    if not value or not _BASE64URL_RE.fullmatch(value):
        raise ValueError("invalid base64url")
    raw = value.rstrip("=")
    return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))


def _is_valid_p256_public_key(value: str) -> bool:
    try:
        decoded = _decode_base64url(value)
    except (ValueError, binascii.Error):
        return False
    if len(decoded) != 65 or decoded[0] != 4:
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric import ec

        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decoded)
    except ImportError:  # pragma: no cover - optional dependency in library-only installs
        return True
    except ValueError:
        return False
    return True


def _normalize_vapid_private_key(private_value: str, public_value: str) -> Optional[str]:
    """Validate a VAPID pair and return pywebpush's canonical raw key string."""

    if not _is_valid_p256_public_key(public_value):
        return None
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        if "-----BEGIN" in private_value:
            private_key = serialization.load_pem_private_key(
                private_value.encode("ascii"), password=None
            )
        else:
            raw_private = _decode_base64url(private_value)
            if len(raw_private) != 32:
                return None
            scalar = int.from_bytes(raw_private, "big")
            private_key = ec.derive_private_key(scalar, ec.SECP256R1())
        if not isinstance(private_key, ec.EllipticCurvePrivateKey):
            return None
        derived_public = private_key.public_key().public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        supplied_public = _decode_base64url(public_value)
        if not isinstance(private_key.curve, ec.SECP256R1) or derived_public != supplied_public:
            return None
        private_scalar = private_key.private_numbers().private_value.to_bytes(32, "big")
        return base64.urlsafe_b64encode(private_scalar).rstrip(b"=").decode("ascii")
    except (ImportError, ValueError, TypeError, binascii.Error, UnicodeEncodeError):
        return None


def _is_valid_auth_secret(value: str) -> bool:
    try:
        decoded = _decode_base64url(value)
    except (ValueError, binascii.Error):
        return False
    return len(decoded) == 16


def _configured_push_hosts() -> tuple[set[str], tuple[str, ...]]:
    exact = set(_DEFAULT_PUSH_HOSTS)
    suffixes = list(_DEFAULT_PUSH_HOST_SUFFIXES)
    for raw_entry in (os.getenv("WEB_PUSH_ALLOWED_HOSTS") or "").split(","):
        entry = raw_entry.strip().lower().rstrip(".")
        if not entry:
            continue
        is_suffix = entry.startswith(".")
        candidate = entry[1:] if is_suffix else entry
        try:
            candidate = candidate.encode("idna").decode("ascii")
        except UnicodeError:
            logger.warning("Ignoring invalid WEB_PUSH_ALLOWED_HOSTS entry")
            continue
        if not _DNS_NAME_RE.fullmatch(candidate) or candidate in {"localhost", "local"}:
            logger.warning("Ignoring unsafe WEB_PUSH_ALLOWED_HOSTS entry")
            continue
        if is_suffix:
            suffixes.append(f".{candidate}")
        else:
            exact.add(candidate)
    return exact, tuple(dict.fromkeys(suffixes))


def validate_push_endpoint(endpoint: str) -> str:
    """Validate a push endpoint before it can ever reach the HTTP client."""

    if not endpoint or endpoint != endpoint.strip() or len(endpoint) > PUSH_ENDPOINT_MAX_LENGTH:
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效")
    if any(ord(char) < 33 or char.isspace() for char in endpoint):
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效")
    try:
        parsed = urlsplit(endpoint)
        port = parsed.port
    except ValueError as exc:
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效") from exc
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or port not in {None, 443}
    ):
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效")
    if parsed.hostname.endswith("."):
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效")
    try:
        hostname = parsed.hostname.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise PushSubscriptionProblem("INVALID_PUSH_ENDPOINT", "Push 订阅地址无效") from exc
    exact, suffixes = _configured_push_hosts()
    if hostname not in exact and not any(hostname.endswith(suffix) for suffix in suffixes):
        raise PushSubscriptionProblem(
            "PUSH_ENDPOINT_NOT_ALLOWED",
            "该 Push 服务地址不在允许范围内",
        )
    return endpoint


def validate_push_subscription(endpoint: str, p256dh: str, auth: str) -> None:
    validate_push_endpoint(endpoint)
    if (
        len(p256dh) > PUSH_P256DH_MAX_LENGTH
        or not _is_valid_p256_public_key(p256dh)
        or len(auth) > PUSH_AUTH_MAX_LENGTH
        or not _is_valid_auth_secret(auth)
    ):
        raise PushSubscriptionProblem("INVALID_PUSH_KEYS", "Push 订阅密钥无效")


def _parse_jupiter_prices_payload(
    payload: Any,
    batch: List[str],
    result: Dict[str, float],
) -> None:
    if not isinstance(payload, dict):
        return
    for mint in batch:
        row = payload.get(mint)
        raw_price = row.get("usdPrice") if isinstance(row, dict) else row
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            continue
        if price > 0:
            result[mint] = price


def fetch_jupiter_prices_usd(mints: Iterable[str]) -> Dict[str, float]:
    """Fetch at most 50 mints per Jupiter Price V3 request."""
    unique = list(dict.fromkeys(mint for mint in mints if SOLANA_MINT_RE.fullmatch(mint)))
    if not unique:
        return {}
    url = os.getenv("JUPITER_PRICE_URL", "https://api.jup.ag/price/v3")
    api_key = (os.getenv("JUPITER_API_KEY") or "").strip()
    headers = {"x-api-key": api_key} if api_key else {}
    result: Dict[str, float] = {}
    for start in range(0, len(unique), 50):
        batch = unique[start : start + 50]
        response = http_get(
            url,
            params={"ids": ",".join(batch)},
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        _parse_jupiter_prices_payload(response.json(), batch, result)
    return result


_DEFAULT_FETCH_JUPITER_PRICES_USD = fetch_jupiter_prices_usd


async def fetch_jupiter_prices_usd_async(mints: Iterable[str]) -> Dict[str, float]:
    """Async variant of ``fetch_jupiter_prices_usd`` honoring monkeypatched sync helpers."""
    unique = list(dict.fromkeys(mint for mint in mints if SOLANA_MINT_RE.fullmatch(mint)))
    if not unique:
        return {}
    if fetch_jupiter_prices_usd is not _DEFAULT_FETCH_JUPITER_PRICES_USD:
        return await run_in_external_io(fetch_jupiter_prices_usd, unique)
    url = os.getenv("JUPITER_PRICE_URL", "https://api.jup.ag/price/v3")
    api_key = (os.getenv("JUPITER_API_KEY") or "").strip()
    headers = {"x-api-key": api_key} if api_key else {}
    result: Dict[str, float] = {}
    client = get_async_http_client()
    for start in range(0, len(unique), 50):
        batch = unique[start : start + 50]
        response = await client.get(
            url,
            params={"ids": ",".join(batch)},
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        _parse_jupiter_prices_payload(response.json(), batch, result)
    return result


class WebPushService:
    """VAPID key lifecycle and best-effort Web Push delivery."""

    def __init__(self, storage: TradingStorage):
        self.storage = storage
        self.subject = os.getenv("WEB_PUSH_VAPID_SUBJECT", "mailto:support@noa.local")
        try:
            configured_timeout = float(os.getenv("WEB_PUSH_TIMEOUT_SECONDS", "10"))
        except (TypeError, ValueError):
            configured_timeout = 10.0
        self.timeout_seconds = max(1.0, min(configured_timeout, 30.0))
        self.private_key, self.public_key = self._load_or_create_keys()
        if price_alert_monitor_enabled() and not self.available:
            raise RuntimeError(
                "PRICE_ALERT_MONITOR_ENABLED requires explicit valid WEB_PUSH_VAPID_PRIVATE_KEY "
                "and WEB_PUSH_VAPID_PUBLIC_KEY"
            )

    def _load_or_create_keys(self) -> tuple[str, str]:
        private_key = (os.getenv("WEB_PUSH_VAPID_PRIVATE_KEY") or "").strip()
        public_key = (os.getenv("WEB_PUSH_VAPID_PUBLIC_KEY") or "").strip()
        if private_key and public_key:
            normalized_private = private_key.replace("\\n", "\n")
            canonical_private = _normalize_vapid_private_key(normalized_private, public_key)
            if canonical_private:
                return canonical_private, public_key
            logger.warning("Web Push VAPID key pair is invalid; browser push disabled")
            return "", ""
        if private_key or public_key:
            logger.warning("Web Push VAPID key pair is incomplete; browser push disabled")
            return "", ""
        # A production deployment must inject keys through its secret manager.
        # Never revive or generate a private key from the application database.
        if _is_production() or price_alert_monitor_enabled():
            return "", ""
        stored_private = self.storage.get_app_meta("web_push_vapid_private_key")
        stored_public = self.storage.get_app_meta("web_push_vapid_public_key")
        if stored_private and stored_public:
            canonical_private = _normalize_vapid_private_key(stored_private, stored_public)
            if canonical_private:
                return canonical_private, stored_public
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            key = ec.generate_private_key(ec.SECP256R1())
            private_key = base64.urlsafe_b64encode(
                key.private_numbers().private_value.to_bytes(32, "big")
            ).rstrip(b"=").decode("ascii")
            point = key.public_key().public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
            public_key = base64.urlsafe_b64encode(point).rstrip(b"=").decode("ascii")
            self.storage.set_app_meta("web_push_vapid_private_key", private_key)
            self.storage.set_app_meta("web_push_vapid_public_key", public_key)
            return private_key, public_key
        except Exception as exc:  # pragma: no cover - deployment dependency failure
            logger.warning(
                "web_push_vapid_unavailable exception_type=%s",
                type(exc).__name__,
            )
            return "", ""

    @property
    def available(self) -> bool:
        return bool(self.private_key and self.public_key)

    def deliver(self, notification: Dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            from pywebpush import WebPushException, webpush
        except ImportError:
            logger.warning("pywebpush is not installed; browser push disabled")
            return
        data = json.dumps(
            {
                "title": notification.get("title"),
                "body": notification.get("body"),
                **dict(notification.get("payload") or {}),
            },
            ensure_ascii=False,
        )
        for subscription in self.storage.list_push_subscriptions(notification["user_id"]):
            try:
                validate_push_subscription(
                    str(subscription.get("endpoint") or ""),
                    str(subscription.get("p256dh") or ""),
                    str(subscription.get("auth") or ""),
                )
            except PushSubscriptionProblem:
                logger.warning("Ignoring and deleting an invalid stored Web Push subscription")
                self.storage.delete_push_subscription(
                    notification["user_id"], str(subscription.get("endpoint") or "")
                )
                continue
            info = {
                "endpoint": subscription["endpoint"],
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
            }
            try:
                with _NoRedirectSession() as http_session:
                    webpush(
                        subscription_info=info,
                        data=data,
                        vapid_private_key=self.private_key,
                        vapid_claims={"sub": self.subject},
                        timeout=self.timeout_seconds,
                        requests_session=http_session,
                    )
            except (WebPushException, requests.RequestException, ValueError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in {404, 410}:
                    self.storage.delete_push_subscription(
                        notification["user_id"], subscription["endpoint"]
                    )
                else:
                    logger.info(
                        "web_push_delivery_failed exception_type=%s",
                        type(exc).__name__,
                    )


class PriceAlertMonitor:
    def __init__(self, storage: TradingStorage, push: WebPushService):
        self.storage = storage
        self.push = push
        self.interval_seconds = max(10, int(os.getenv("PRICE_ALERT_INTERVAL_SECONDS", "30")))
        self.required_hits = max(1, int(os.getenv("PRICE_ALERT_REQUIRED_HITS", "2")))
        self._stop = asyncio.Event()

    def tick(self) -> int:
        expire_fn = getattr(self.storage, "expire_due_price_alerts", None)
        if callable(expire_fn):
            expire_fn()
        alerts = self.storage.list_active_price_alerts()
        prices = fetch_jupiter_prices_usd(row["mint"] for row in alerts)
        delivered = 0
        for alert in alerts:
            price = prices.get(str(alert.get("mint") or ""))
            if price is None:
                continue
            notification = self.storage.process_price_sample(
                str(alert["id"]), price, required_hits=self.required_hits
            )
            if notification:
                delivered += 1
                self.push.deliver(notification)
        return delivered

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                try:
                    await asyncio.to_thread(self.tick)
                except Exception as exc:
                    logger.info(
                        "price_alert_monitor_tick_failed exception_type=%s",
                        type(exc).__name__,
                    )

    def stop(self) -> None:
        self._stop.set()


def default_alert_expiry_iso(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
