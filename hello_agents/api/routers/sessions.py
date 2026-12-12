"""Noa sessions responsibilities."""

from __future__ import annotations
import logging
from fastapi import APIRouter
from fastapi.responses import JSONResponse
import hello_agents.api.chat_response as chat_response_module
import hello_agents.api.request_context as request_context_module
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
import hello_agents.api.wallet_auth as wallet_auth_module
from hello_agents.api.dependencies import ApplicationServices

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    auth_store = services.auth_store
    profile_store = services.profile_store

    @app.get("/chat/sessions")
    async def chat_sessions_list(user_id: str, limit: int = 50):
        req = request_context_module._current_request.get()
        auth_uid, err = wallet_auth_module.require_auth_user(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not user_id:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 user_id"}
            )
        if user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该用户会话"}
            )
        rows = _storage.list_sessions(user_id, min(limit, 200))
        return JSONResponse(content={"ok": True, "user_id": user_id, "sessions": rows})

    @app.get("/chat/sessions/{session_id}")
    async def chat_session_detail(session_id: str, user_id: str):
        req = request_context_module._current_request.get()
        auth_uid, err = wallet_auth_module.require_auth_user(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not user_id:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 user_id"}
            )
        if user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该会话"}
            )
        owner = _storage.get_session_owner(session_id)
        if owner is None:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "会话不存在"}
            )
        if owner != user_id:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该会话"}
            )
        profile = profile_store.get(user_id)
        wallet_asset_refs = trading_chat_ui_module.asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        msgs = trading_chat_ui_module.repair_ungrounded_history_actions(
            trading_chat_ui_module.hydrate_legacy_swap_intents(
                _storage.list_messages(session_id),
                asset_refs=wallet_asset_refs,
            ),
            profile=profile,
        )
        msgs = chat_response_module.repair_protocol_artifact_history(msgs)
        return JSONResponse(
            content={
                "ok": True,
                "session_id": session_id,
                "user_id": user_id,
                "messages": msgs,
            }
        )

    return app
