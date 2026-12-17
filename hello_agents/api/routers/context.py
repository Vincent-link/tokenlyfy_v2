"""Noa context responsibilities."""

from __future__ import annotations
import asyncio
import logging
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import UserContextResponse
from hello_agents.api.services.auth import require_auth_user

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    profile_store = services.profile_store

    @app.get(
        "/user/context",
        responses={200: {"model": UserContextResponse}},
    )
    async def user_context(
        user_id: str | None = Query(None),
        auth_uid: str = Depends(require_auth_user),
    ):
        """供首页/推荐：是否已连接钱包、connections、余额摘要。"""
        if user_id and user_id.strip() and user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "user_id 与登录凭证不一致"},
            )
        uid = str(auth_uid or "").strip()
        p = await asyncio.to_thread(profile_store.get, uid)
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
