"""Noa auth responsibilities."""

from __future__ import annotations
import asyncio
import logging
import os
from typing import Any
from fastapi import APIRouter, BackgroundTasks as FastAPIBackgroundTasks, Request
from fastapi.responses import JSONResponse
from hello_agents.infrastructure.database import db_operational_errors
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.configuration as configuration_module
import hello_agents.api.services.wallet as wallet_service
import hello_agents.api.wallet_auth as wallet_auth_module
import hello_agents.wallet as wallet_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.executors import run_in_critical_db, run_in_external_io
from hello_agents.api.rate_limit import allow_rate_limit
from hello_agents.api.schemas import (
    WalletLinkRequest,
    WalletLinkResponse,
    WalletNonceRequest,
    WalletNonceResponse,
    WalletSessionResponse,
    json_body_openapi,
)

logger = logging.getLogger(__name__)


def _should_use_secure_cookie(req: Request, chat_runtime: Any) -> bool:
    cookie_secure_mode = (
        os.getenv("WALLET_AUTH_COOKIE_SECURE", "auto").strip().lower()
    )
    forwarded_proto = (
        str(req.headers.get("x-forwarded-proto") or "")
        .split(",", 1)[0]
        .strip()
        .lower()
    )
    if cookie_secure_mode in ("1", "true", "yes"):
        return True
    if cookie_secure_mode in ("0", "false", "no"):
        return False
    if (
        (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development")
        .strip()
        .lower()
        in {"production", "prod"}
    ):
        return True
    trusted_forwarded_https = (
        forwarded_proto == "https"
        and chat_runtime_module.is_trusted_proxy_request(req, chat_runtime)
    )
    return trusted_forwarded_https or str(getattr(req.url, "scheme", "")).lower() == "https"


def build(services: ApplicationServices):
    app = APIRouter()
    auth_lookup_timeout_seconds = services.auth_lookup_timeout_seconds
    auth_store = services.auth_store
    chat_runtime = services.chat_runtime
    profile_store = services.profile_store
    rate_limiter = services.rate_limiter

    @app.post(
        "/wallet/auth/nonce",
        openapi_extra=json_body_openapi(WalletNonceRequest),
        responses={200: {"model": WalletNonceResponse}},
    )
    async def wallet_auth_nonce(req: Request):
        if req is None:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": "missing request context"},
            )
        try:
            body = await req.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "请求格式无效"}
            )
        address = str(body.get("address") or "")
        origin = str(body.get("origin") or "")
        addr = (address or "").strip()
        if not addr:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 address"}
            )
        client_host = chat_runtime_module.client_ip_for_rate_limit(req, chat_runtime)
        if not await allow_rate_limit(
            rate_limiter, f"wallet-nonce:{client_host}", limit=10, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error": "登录请求过于频繁，请稍后重试"},
            )
        if not await allow_rate_limit(
            rate_limiter, f"wallet-nonce-address:{addr}", limit=6, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error": "该钱包登录请求过于频繁，请稍后重试"},
            )
        request_origin = str(req.headers.get("origin") or origin or "").strip()
        try:
            payload = await run_in_critical_db(
                auth_store.create_nonce,
                addr,
                origin=request_origin,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": str(exc)}
            )
        response = JSONResponse(content={"ok": True, **payload})
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return response

    @app.get(
        "/wallet/auth/session",
        responses={200: {"model": WalletSessionResponse}},
    )
    async def wallet_auth_session(req: Request):
        if req is None:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": "missing request context"},
            )
        auth_token = wallet_auth_module.extract_bearer_token(req.headers) or ""
        if not auth_token:
            return JSONResponse(
                status_code=401,
                content={
                    "ok": False,
                    "code": "AUTH_REQUIRED",
                    "error": "缺少登录凭证，请先使用 Solana 钱包签名登录",
                },
            )
        # Only this explicit session heartbeat refreshes idle activity. Other
        # authenticated requests may be automatic polling and must not keep a
        # genuinely idle browser session alive forever.
        _auth_db_errors: tuple[type[BaseException], ...] = (
            TimeoutError,
            OSError,
            *db_operational_errors(),
        )
        try:
            from hello_agents.api.services.auth import lookup_auth_session

            session = await lookup_auth_session(
                auth_store,
                auth_token,
                timeout_seconds=auth_lookup_timeout_seconds,
                touch=True,
            )
        except _auth_db_errors as exc:
            logger.warning(
                "wallet_auth_session_unavailable exception_type=%s trace_id=%s",
                type(exc).__name__,
                getattr(req.state, "trace_id", ""),
            )
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "code": "AUTH_UNAVAILABLE",
                    "error": "登录状态校验暂时不可用，请稍后重试",
                    "retryable": True,
                },
            )
        if not session or not session.get("user_id"):
            return JSONResponse(
                status_code=401,
                content={
                    "ok": False,
                    "code": "AUTH_EXPIRED",
                    "error": "登录已过期或无效，请重新签名登录",
                },
            )
        return JSONResponse(
            content={
                "ok": True,
                "user_id": session["user_id"],
                "address": session.get("address"),
                "expires_at": session.get("expires_at"),
            }
        )

    @app.post("/wallet/auth/logout")
    async def wallet_auth_logout(req: Request):
        if req is None:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": "missing request context"},
            )
        token = wallet_auth_module.extract_bearer_token(req.headers)
        if token:
            await run_in_critical_db(auth_store.revoke_token, token)
        response = JSONResponse(content={"ok": True})
        secure_cookie = _should_use_secure_cookie(req, chat_runtime)
        response.delete_cookie(
            "tokenlyfy_session",
            path="/",
            httponly=True,
            secure=secure_cookie,
            samesite="lax",
        )
        return response

    @app.post(
        "/wallet/link",
        openapi_extra=json_body_openapi(WalletLinkRequest),
        responses={200: {"model": WalletLinkResponse}},
    )
    async def wallet_link(req: Request, background_tasks: FastAPIBackgroundTasks):
        """
        Web3 登录：body 需含 connections、message、signature。
        校验 ed25519 签名后立即签发会话，余额在后台同步。
        """
        if req is None:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": "missing request context"},
            )
        try:
            body = await req.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "请求格式无效"}
            )
        connections = wallet_service._connections_from_body(body)
        if not connections:
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "error": "缺少有效 connections（需 chain_id 与 address）",
                },
            )
        if len(connections) != 1:
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "error": "当前登录只接受一个已签名的 Solana 钱包地址",
                },
            )
        message = str(body.get("message") or "").strip()
        signature = str(body.get("signature") or "").strip()
        challenge_id = str(
            body.get("challenge_id") or body.get("request_id") or ""
        ).strip()
        if not message or not signature:
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "error": "缺少 message 或 signature，请使用 Solana 钱包签名登录",
                },
            )
        primary = connections[0]
        if primary.chain_id != wallet_module.ChainId.SOLANA:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "当前仅支持 Solana 签名登录"},
            )
        address = primary.address.strip()
        client_host = chat_runtime_module.client_ip_for_rate_limit(req, chat_runtime)
        if not await allow_rate_limit(
            rate_limiter, f"wallet-link-ip:{client_host}", limit=10, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error": "登录请求过于频繁，请稍后重试"},
            )
        if not await allow_rate_limit(
            rate_limiter, f"wallet-link-address:{address}", limit=6, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error": "该钱包登录请求过于频繁，请稍后重试"},
            )
        local_dev_bypass = configuration_module._allow_local_dev_auth_bypass(
            req, signature
        )
        if not local_dev_bypass:
            request_origin = str(req.headers.get("origin") or "").strip().rstrip("/")
            if not request_origin:
                return JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": "缺少登录来源 Origin，请重新获取登录请求",
                    },
                )
            if not await run_in_critical_db(
                auth_store.validate_signed_message,
                address,
                message,
                challenge_id=challenge_id,
                origin=request_origin,
            ):
                return JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": "登录消息无效或 nonce 已过期，请重新获取",
                    },
                )
            if not wallet_auth_module.verify_solana_signature(
                address, message, signature
            ):
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "error": "签名验证失败，请确认钱包已解锁并使用正确账户",
                    },
                )
            if not await run_in_critical_db(
                auth_store.consume_signed_challenge,
                address,
                message,
                challenge_id=challenge_id,
                origin=request_origin,
            ):
                return JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": "登录消息无效或 nonce 已被使用，请重新获取",
                    },
                )
        try:
            user_id = wallet_service._derive_user_id_from_connections(connections)
        except ValueError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
        verified_connections = [primary]
        conns_dict = [{"chain_id": primary.chain_id.value, "address": primary.address}]
        await run_in_critical_db(
            profile_store.update,
            user_id,
            wallet_connections=conns_dict,
        )
        session = await run_in_critical_db(auth_store.create_session, user_id, address)

        async def _run_wallet_sync() -> None:
            await run_in_external_io(
                wallet_service._sync_wallet_profile,
                profile_store,
                user_id,
                verified_connections,
            )

        background_tasks.add_task(_run_wallet_sync)
        response = JSONResponse(
            content={
                "ok": True,
                "user_id": user_id,
                # Kept as null for response-schema compatibility. Browser
                # sessions are exclusively delivered through HttpOnly Cookie.
                "auth_token": None,
                "auth_expires_at": session["expires_at"],
                "connections": conns_dict,
                "summary": "钱包已验证，链上资产正在后台同步",
                "sync_status": "scheduled",
            },
        )
        secure_cookie = _should_use_secure_cookie(req, services.chat_runtime)
        ttl_days = wallet_auth_module.get_session_ttl_days(
            getattr(services, "settings", None)
        )
        response.set_cookie(
            "tokenlyfy_session",
            session["auth_token"],
            max_age=ttl_days * 24 * 60 * 60,
            httponly=True,
            secure=secure_cookie,
            samesite="lax",
            path="/",
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        return response

    return app
