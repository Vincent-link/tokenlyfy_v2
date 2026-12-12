"""Noa context responsibilities."""

from __future__ import annotations
import logging
from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
import hello_agents.api.request_context as request_context_module
import hello_agents.api.wallet_auth as wallet_auth_module
from hello_agents.api.dependencies import ApplicationServices

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    auth_store = services.auth_store
    profile_store = services.profile_store

    @app.get("/user/context")
    async def user_context(user_id: str | None = Query(None)):
        """供首页/推荐：是否已连接钱包、connections、余额摘要。"""
        req = request_context_module._current_request.get()
        auth_uid, err = wallet_auth_module.require_auth_user(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if user_id and user_id.strip() and user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "user_id 与登录凭证不一致"},
            )
        uid = str(auth_uid or "").strip()
        p = profile_store.get(uid)
        if not p:
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "connected": False,
                    "wallet_connections": [],
                    "balance_summary": None,
                    "synced_at": None,
                }
            )
        wc = p.wallet_connections or []
        return JSONResponse(
            content={
                "ok": True,
                "user_id": uid,
                "connected": len(wc) > 0,
                "wallet_connections": wc,
                "balance_summary": p.wallet_summary_only() or None,
                "synced_at": p.wallet_synced_at or None,
            }
        )

    return app
