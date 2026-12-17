"""Noa sessions responsibilities."""

from __future__ import annotations
import asyncio
import logging
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
import hello_agents.api.chat_response as chat_response_module
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import (
    ChatSessionDetailResponse,
    ChatSessionListResponse,
)
from hello_agents.api.services.auth import require_auth_user

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    profile_store = services.profile_store

    @app.get(
        "/chat/sessions",
        responses={200: {"model": ChatSessionListResponse}},
    )
    async def chat_sessions_list(
        user_id: str,
        limit: int = 50,
        auth_uid: str = Depends(require_auth_user),
    ):
        if not user_id:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 user_id"}
            )
        if user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该用户会话"}
            )
        bounded_limit = max(1, min(int(limit), 200))
        rows = await asyncio.to_thread(_storage.list_sessions, auth_uid, bounded_limit)
        return JSONResponse(content={"ok": True, "user_id": auth_uid, "sessions": rows})

    @app.get(
        "/chat/sessions/{session_id}",
        responses={200: {"model": ChatSessionDetailResponse}},
    )
    async def chat_session_detail(
        session_id: str,
        user_id: str,
        limit: int = Query(200, ge=1, le=1000),
        before_id: int | None = Query(None, ge=1),
        auth_uid: str = Depends(require_auth_user),
    ):
        if not user_id:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 user_id"}
            )
        if user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该会话"}
            )
        owner = await asyncio.to_thread(_storage.get_session_owner, session_id)
        if owner is None:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "会话不存在"}
            )
        if owner != auth_uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该会话"}
            )
        profile, raw_msgs = await asyncio.gather(
            asyncio.to_thread(profile_store.get, auth_uid),
            asyncio.to_thread(
                _storage.list_messages,
                session_id,
                limit=limit + 1,
                before_id=before_id,
                latest=True,
            ),
        )
        has_more = len(raw_msgs) > limit
        if has_more:
            raw_msgs = raw_msgs[1:]
        next_before_id = raw_msgs[0]["id"] if (has_more and raw_msgs) else None
        wallet_asset_refs = trading_chat_ui_module.asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        msgs = trading_chat_ui_module.repair_ungrounded_history_actions(
            trading_chat_ui_module.hydrate_legacy_swap_intents(
                raw_msgs,
                asset_refs=wallet_asset_refs,
            ),
            profile=profile,
        )
        msgs = chat_response_module.repair_protocol_artifact_history(msgs)
        return JSONResponse(
            content={
                "ok": True,
                "session_id": session_id,
                "user_id": auth_uid,
                "messages": msgs,
                "has_more": has_more,
                "next_before_id": next_before_id,
            }
        )

    return app
