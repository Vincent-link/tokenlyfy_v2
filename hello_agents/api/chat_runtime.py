"""Reliability and abuse-control primitives for the trading chat endpoints.

This module deliberately has no FastAPI dependency.  Keeping the policies small
and framework-neutral makes them cheap to unit test and prevents the streaming
route from growing another set of subtly different limits.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional

from hello_agents.api.i18n import t


def _bounded_env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _bounded_env_float(
    name: str, default: float, minimum: float, maximum: float
) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


@dataclass(frozen=True)
class ChatRuntimeConfig:
    """Validated limits used by both regular and streaming chat requests."""

    max_message_bytes: int = 8 * 1024
    max_body_bytes: int = 16 * 1024
    deadline_seconds: float = 90.0
    queue_capacity: int = 128
    heartbeat_seconds: float = 8.0
    user_rate_limit: int = 20
    ip_rate_limit: int = 60
    rate_window_seconds: int = 60
    trusted_proxy_cidrs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExpensiveEndpointRateLimitConfig:
    """Validated budgets for authenticated RPC/LLM-backed read endpoints.

    Cache-only reads deliberately do not consume these budgets.  The limits are
    evaluated for both the authenticated user and resolved client IP so one
    wallet cannot fan out through many addresses and one caller cannot rotate
    wallets to bypass upstream-cost controls.
    """

    window_seconds: int = 60
    portfolio_refresh_user: int = 6
    portfolio_refresh_ip: int = 30
    activities_sync_user: int = 8
    activities_sync_ip: int = 40
    activities_backfill_user: int = 2
    activities_backfill_ip: int = 10
    recommended_generation_user: int = 4
    recommended_generation_ip: int = 20


def load_expensive_endpoint_rate_limit_config() -> ExpensiveEndpointRateLimitConfig:
    """Load endpoint budgets with conservative, non-disableable bounds."""

    return ExpensiveEndpointRateLimitConfig(
        window_seconds=_bounded_env_int(
            "EXPENSIVE_ENDPOINT_RATE_WINDOW_SECONDS", 60, 10, 3600
        ),
        portfolio_refresh_user=_bounded_env_int(
            "WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_USER", 6, 1, 120
        ),
        portfolio_refresh_ip=_bounded_env_int(
            "WALLET_PORTFOLIO_REFRESH_RATE_LIMIT_IP", 30, 1, 500
        ),
        activities_sync_user=_bounded_env_int(
            "WALLET_ACTIVITIES_SYNC_RATE_LIMIT_USER", 8, 1, 120
        ),
        activities_sync_ip=_bounded_env_int(
            "WALLET_ACTIVITIES_SYNC_RATE_LIMIT_IP", 40, 1, 500
        ),
        activities_backfill_user=_bounded_env_int(
            "WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_USER", 2, 1, 30
        ),
        activities_backfill_ip=_bounded_env_int(
            "WALLET_ACTIVITIES_BACKFILL_RATE_LIMIT_IP", 10, 1, 120
        ),
        recommended_generation_user=_bounded_env_int(
            "RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_USER", 4, 1, 60
        ),
        recommended_generation_ip=_bounded_env_int(
            "RECOMMENDED_PROMPTS_GENERATION_RATE_LIMIT_IP", 20, 1, 240
        ),
    )


def load_chat_runtime_config() -> ChatRuntimeConfig:
    max_message_bytes = _bounded_env_int(
        "TRADING_CHAT_MAX_MESSAGE_BYTES", 8 * 1024, 1024, 32 * 1024
    )
    max_body_bytes = _bounded_env_int(
        "TRADING_CHAT_MAX_BODY_BYTES", 16 * 1024, 4 * 1024, 64 * 1024
    )
    # The envelope must always be able to hold the message plus small JSON
    # metadata such as user_id and session_id.
    max_body_bytes = max(max_body_bytes, max_message_bytes + 1024)
    trusted_proxy_cidrs = tuple(
        value.strip()
        for value in os.getenv("TRUSTED_PROXY_CIDRS", "").split(",")
        if value.strip()
    )
    return ChatRuntimeConfig(
        max_message_bytes=max_message_bytes,
        max_body_bytes=max_body_bytes,
        deadline_seconds=_bounded_env_float(
            "TRADING_CHAT_DEADLINE_SECONDS", 90.0, 5.0, 180.0
        ),
        queue_capacity=_bounded_env_int(
            "TRADING_CHAT_STREAM_QUEUE_CAPACITY", 128, 16, 512
        ),
        # Eight seconds is the operational target.  Never allow configuration
        # to make proxy keepalive less frequent than every eight seconds.
        heartbeat_seconds=_bounded_env_float(
            "TRADING_CHAT_HEARTBEAT_SECONDS", 8.0, 3.0, 8.0
        ),
        user_rate_limit=_bounded_env_int(
            "TRADING_CHAT_RATE_LIMIT_USER", 20, 1, 600
        ),
        ip_rate_limit=_bounded_env_int(
            "TRADING_CHAT_RATE_LIMIT_IP", 60, 1, 2000
        ),
        rate_window_seconds=_bounded_env_int(
            "TRADING_CHAT_RATE_WINDOW_SECONDS", 60, 10, 3600
        ),
        trusted_proxy_cidrs=trusted_proxy_cidrs,
    )


def is_trusted_proxy_request(request: Any, config: ChatRuntimeConfig) -> bool:
    """Return True only when the socket peer belongs to configured proxy CIDRs."""
    peer_raw = str(
        getattr(getattr(request, "client", None), "host", "") or ""
    ).strip()
    try:
        peer_ip = ipaddress.ip_address(peer_raw)
    except ValueError:
        return False
    for cidr in config.trusted_proxy_cidrs:
        try:
            network = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        if peer_ip in network:
            return True
    return False


def client_ip_for_rate_limit(request: Any, config: ChatRuntimeConfig) -> str:
    """Resolve a client IP without trusting caller-controlled forwarding headers.

    ``X-Real-IP`` is accepted only when the socket peer belongs to an explicitly
    configured proxy network.  The bundled nginx overwrites that header, so an
    Internet client cannot prepend a forged address.
    """

    peer_raw = str(
        getattr(getattr(request, "client", None), "host", "unknown") or "unknown"
    ).strip()
    try:
        peer_ip = ipaddress.ip_address(peer_raw)
    except ValueError:
        return peer_raw or "unknown"

    if not is_trusted_proxy_request(request, config):
        return peer_ip.compressed

    forwarded = str(request.headers.get("x-real-ip") or "").strip()
    try:
        return ipaddress.ip_address(forwarded).compressed
    except ValueError:
        return peer_ip.compressed


class ChatRequestProblem(Exception):
    """A safe, structured request error that may be returned to the client."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message

    def payload(self) -> Dict[str, Any]:
        return {"ok": False, "code": self.code, "error": self.message}


async def read_limited_json(request: Any, config: ChatRuntimeConfig) -> Dict[str, Any]:
    """Read one JSON object without accepting an unbounded chunked body."""

    content_length = str(request.headers.get("content-length") or "").strip()
    if content_length:
        try:
            declared_size = int(content_length)
        except ValueError as exc:
            raise ChatRequestProblem(
                400, "INVALID_CONTENT_LENGTH", t("error.invalid_content_length")
            ) from exc
        if declared_size < 0:
            raise ChatRequestProblem(
                400, "INVALID_CONTENT_LENGTH", t("error.invalid_content_length")
            )
        if declared_size > config.max_body_bytes:
            raise ChatRequestProblem(
                413,
                "CHAT_BODY_TOO_LARGE",
                t("error.chat_body_too_large", max_bytes=config.max_body_bytes),
            )

    payload = bytearray()
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            if len(payload) + len(chunk) > config.max_body_bytes:
                raise ChatRequestProblem(
                    413,
                    "CHAT_BODY_TOO_LARGE",
                    t("error.chat_body_too_large", max_bytes=config.max_body_bytes),
                )
            payload.extend(chunk)
    except ChatRequestProblem:
        raise
    except Exception as exc:
        raise ChatRequestProblem(
            400, "INVALID_JSON", t("error.invalid_json_unreadable")
        ) from exc

    try:
        decoded = json.loads(bytes(payload))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ChatRequestProblem(400, "INVALID_JSON", t("error.invalid_json")) from exc
    if not isinstance(decoded, dict):
        raise ChatRequestProblem(400, "INVALID_JSON", t("error.invalid_json_object"))
    return decoded


def required_message(body: Dict[str, Any], config: ChatRuntimeConfig) -> str:
    raw = body.get("message")
    if not isinstance(raw, str) or not raw.strip():
        raise ChatRequestProblem(400, "MESSAGE_REQUIRED", t("error.message_required"))
    message = raw.strip()
    if len(message.encode("utf-8")) > config.max_message_bytes:
        raise ChatRequestProblem(
            413,
            "CHAT_MESSAGE_TOO_LONG",
            t("error.chat_message_too_long", max_bytes=config.max_message_bytes),
        )
    return message


def optional_text(body: Dict[str, Any], field: str, *, max_bytes: int = 512) -> str:
    raw = body.get(field)
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise ChatRequestProblem(
            400, "INVALID_FIELD", t("error.field_must_be_string", field=field)
        )
    value = raw.strip()
    if len(value.encode("utf-8")) > max_bytes:
        raise ChatRequestProblem(
            400, "INVALID_FIELD", t("error.field_too_long", field=field)
        )
    return value


class TurnLockUnavailableError(RuntimeError):
    """Raised when the distributed session turn lock backend fails."""


class SessionTurnRegistry:
    """Reject overlapping turns for one session within this API process.

    The token guards against an old request accidentally releasing a newer turn.
    For multi-worker / multi-replica deployments, use RedisSessionTurnRegistry
    via create_session_turn_registry().
    """

    def __init__(self) -> None:
        self._active: Dict[str, str] = {}
        self._lock = threading.Lock()

    def acquire(self, session_id: str) -> Optional[str]:
        token = uuid.uuid4().hex
        with self._lock:
            if session_id in self._active:
                return None
            self._active[session_id] = token
        return token

    def release(self, session_id: str, token: str) -> None:
        with self._lock:
            if self._active.get(session_id) == token:
                self._active.pop(session_id, None)

    async def acquire_async(self, session_id: str) -> Optional[str]:
        return self.acquire(session_id)

    async def release_async(self, session_id: str, token: str) -> None:
        self.release(session_id, token)

    async def aclose(self) -> None:
        return None


class RedisSessionTurnRegistry:
    """Distributed session turn lock backed by Redis SET NX EX + Lua token release."""

    _RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""

    def __init__(self, redis_url: str, *, ttl_seconds: int = 120) -> None:
        import redis

        self._redis_url = redis_url
        self._ttl_seconds = max(15, int(ttl_seconds))
        self._redis = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self._release_script = self._redis.register_script(self._RELEASE_SCRIPT)
        self._redis.ping()
        self._async_loop: asyncio.AbstractEventLoop | None = None
        self._async_redis: Any = None
        self._async_release_script: Any = None

    @staticmethod
    def _key(session_id: str) -> str:
        return f"noa:chat-turn:{session_id}"

    def _get_async_clients(self) -> tuple[Any, Any]:
        import redis.asyncio as redis_async

        loop = asyncio.get_running_loop()
        if self._async_redis is None or self._async_loop is not loop:
            self._async_redis = redis_async.Redis.from_url(
                self._redis_url,
                decode_responses=True,
                socket_connect_timeout=1,
                socket_timeout=1,
            )
            self._async_release_script = self._async_redis.register_script(
                self._RELEASE_SCRIPT
            )
            self._async_loop = loop
        return self._async_redis, self._async_release_script

    def acquire(self, session_id: str) -> Optional[str]:
        token = uuid.uuid4().hex
        try:
            acquired = self._redis.set(
                self._key(session_id),
                token,
                nx=True,
                ex=self._ttl_seconds,
            )
            return token if acquired else None
        except Exception as exc:
            raise TurnLockUnavailableError("chat turn lock backend unavailable") from exc

    def release(self, session_id: str, token: str) -> None:
        try:
            self._release_script(keys=[self._key(session_id)], args=[token])
        except Exception:
            pass

    async def acquire_async(self, session_id: str) -> Optional[str]:
        if not getattr(self, "_redis_url", None):
            return await asyncio.to_thread(self.acquire, session_id)
        token = uuid.uuid4().hex
        try:
            client, _ = self._get_async_clients()
            acquired = await client.set(
                self._key(session_id),
                token,
                nx=True,
                ex=self._ttl_seconds,
            )
            return token if acquired else None
        except Exception as exc:
            raise TurnLockUnavailableError("chat turn lock backend unavailable") from exc

    async def release_async(self, session_id: str, token: str) -> None:
        if not getattr(self, "_redis_url", None):
            await asyncio.to_thread(self.release, session_id, token)
            return
        try:
            _, script = self._get_async_clients()
            await script(keys=[self._key(session_id)], args=[token])
        except Exception:
            pass

    async def aclose(self) -> None:
        async_client = getattr(self, "_async_redis", None)
        if async_client is not None:
            try:
                await async_client.aclose()
            except Exception:
                pass
            self._async_redis = None
            self._async_release_script = None
            self._async_loop = None
        sync_client = getattr(self, "_redis", None)
        if sync_client is not None:
            try:
                sync_client.close()
            except Exception:
                pass


async def acquire_turn_lock(registry: Any, session_id: str) -> Optional[str]:
    """Acquire a session turn lock without blocking the event loop when async is supported."""
    acquire_async = getattr(registry, "acquire_async", None)
    if callable(acquire_async):
        return await acquire_async(session_id)
    return await asyncio.to_thread(registry.acquire, session_id)


async def release_turn_lock(registry: Any, session_id: str, token: str) -> None:
    """Release a session turn lock without blocking the event loop when async is supported."""
    release_async = getattr(registry, "release_async", None)
    if callable(release_async):
        await release_async(session_id, token)
        return
    await asyncio.to_thread(registry.release, session_id, token)


def create_session_turn_registry(
    config: ChatRuntimeConfig,
    *,
    redis_url: str | None = None,
) -> SessionTurnRegistry | RedisSessionTurnRegistry:
    """Select Redis-backed distributed turn locks when Redis is active."""
    resolved = (
        redis_url
        if redis_url is not None
        else (os.getenv("CHAT_TURN_REDIS_URL") or "").strip()
    )
    if resolved:
        ttl = max(30, int(config.deadline_seconds) + 30)
        return RedisSessionTurnRegistry(resolved, ttl_seconds=ttl)
    return SessionTurnRegistry()


class BoundedEventBuffer:
    """Non-blocking bounded queue for browser-facing stream events."""

    def __init__(self, capacity: int) -> None:
        self.queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=capacity)
        self.closed = False

    def offer(self, event: Dict[str, Any]) -> bool:
        if self.closed:
            return False
        try:
            self.queue.put_nowait(event)
            return True
        except asyncio.QueueFull:
            return False

    def close_with(self, event: Dict[str, Any]) -> None:
        """Always make room for the terminal event so consumers cannot hang."""

        if self.closed:
            return
        self.closed = True
        while True:
            try:
                self.queue.put_nowait(event)
                return
            except asyncio.QueueFull:
                try:
                    self.queue.get_nowait()
                except asyncio.QueueEmpty:  # pragma: no cover - defensive race guard
                    return


def public_chat_error(exc: BaseException) -> Dict[str, Any]:
    """Return a stable public error contract without leaking exception text."""

    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return {
            "type": "error",
            "code": "CHAT_TIMEOUT",
            "error": t("error.chat_timeout"),
        }
    return {
        "type": "error",
        "code": "CHAT_SERVICE_UNAVAILABLE",
        "error": t("error.chat_service_unavailable"),
    }
