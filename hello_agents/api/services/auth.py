"""Bounded authentication for async API handlers."""
from __future__ import annotations

import asyncio
from fastapi.responses import JSONResponse
from hello_agents.api.wallet_auth import extract_bearer_token
from hello_agents.infrastructure.database import db_operational_errors


async def authenticate_request(headers, auth_store, timeout_seconds: float = 1.5):
    token = extract_bearer_token(headers)
    if token:
        try:
            session = await asyncio.wait_for(
                asyncio.to_thread(auth_store.get_session, token),
                timeout=max(0.05, timeout_seconds),
            )
        except (TimeoutError, OSError, *db_operational_errors()):
            return None, JSONResponse(status_code=503, content={
                "ok": False, "code": "AUTH_SERVICE_UNAVAILABLE", "retryable": True,
                "error": "登录服务暂时不可用，请稍后重试",
            })
        if session:
            return session, None
    return None, JSONResponse(status_code=401, content={
        "ok": False, "code": "AUTH_REQUIRED",
        "error": "登录已过期或无效，请重新签名登录",
    })
