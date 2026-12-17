"""Bounded authentication and FastAPI Depends helpers for API handlers."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any, Dict, Optional, Tuple
from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.executors import run_in_critical_db
from hello_agents.api.i18n import t
from hello_agents.api.wallet_auth import extract_bearer_token
from hello_agents.infrastructure.database import db_operational_errors


class AuthHttpError(Exception):
    """Structured authentication error raised inside FastAPI dependencies."""

    def __init__(self, status_code: int, content: Dict[str, Any]) -> None:
        super().__init__(str(content.get("error") or status_code))
        self.status_code = status_code
        self.content = content


async def lookup_auth_session(
    auth_store: Any,
    token: str,
    timeout_seconds: float = 1.5,
    *,
    touch: bool = False,
) -> Any:
    """Run session lookup off the event loop with a bounded wait."""
    lookup = (
        partial(auth_store.get_session, token, touch=True)
        if touch
        else partial(auth_store.get_session, token)
    )
    return await asyncio.wait_for(
        run_in_critical_db(lookup),
        timeout=max(0.05, timeout_seconds),
    )


async def _resolve_auth_session(
    headers: Any,
    auth_store: Any,
    timeout_seconds: float = 1.5,
    *,
    catch_db_errors: bool = True,
) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, Dict[str, Any]]]]:
    token = extract_bearer_token(headers)
    if not token:
        return None, (
            401,
            {
                "ok": False,
                "code": "AUTH_REQUIRED",
                "error": t("error.auth_required"),
            },
        )
    _auth_db_errors: tuple[type[BaseException], ...] = (
        TimeoutError,
        OSError,
        *(db_operational_errors() if catch_db_errors else ()),
    )
    try:
        session = await lookup_auth_session(
            auth_store,
            token,
            timeout_seconds=timeout_seconds,
        )
    except _auth_db_errors:
        return None, (
            503,
            {
                "ok": False,
                "code": "AUTH_SERVICE_UNAVAILABLE",
                "retryable": True,
                "error": t("error.auth_service_unavailable"),
            },
        )
    if not session:
        return None, (
            401,
            {
                "ok": False,
                "code": "AUTH_REQUIRED",
                "error": t("error.auth_invalid"),
            },
        )
    return dict(session), None


async def authenticate_request(
    headers: Any,
    auth_store: Any,
    timeout_seconds: float = 1.5,
) -> Tuple[Optional[Dict[str, Any]], Optional[JSONResponse]]:
    """Verify session cookie/bearer token and return (session, None) or (None, JSONResponse)."""
    session, error = await _resolve_auth_session(
        headers,
        auth_store,
        timeout_seconds=timeout_seconds,
    )
    if error is not None:
        status_code, content = error
        return None, JSONResponse(status_code=status_code, content=content)
    return session, None


def get_services(request: Request) -> ApplicationServices:
    """Resolve the initialized ApplicationServices container from app state."""
    return request.app.state.services


async def require_auth_session(
    request: Request,
    services: ApplicationServices = Depends(get_services),
) -> Dict[str, Any]:
    """FastAPI dependency returning the authenticated session dict or raising AuthHttpError."""
    session, error = await _resolve_auth_session(
        request.headers,
        services.auth_store,
        timeout_seconds=services.auth_lookup_timeout_seconds,
        catch_db_errors=False,
    )
    if error is not None or session is None:
        status_code, content = error or (
            401,
            {
                "ok": False,
                "code": "AUTH_REQUIRED",
                "error": t("error.auth_invalid"),
            },
        )
        raise AuthHttpError(status_code, content)
    return session


async def require_auth_user(
    session: Dict[str, Any] = Depends(require_auth_session),
) -> str:
    """FastAPI dependency returning the authenticated user_id."""
    return str(session["user_id"])
