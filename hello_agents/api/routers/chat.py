"""Noa chat responsibilities."""

from __future__ import annotations
import asyncio
import json
import logging
import os
import threading
import uuid
from typing import Any, Dict
from fastapi import APIRouter
from fastapi.responses import JSONResponse, StreamingResponse
import hello_agents.api.chat_assets as chat_assets_module
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.diagnostics as diagnostics_module
import hello_agents.api.request_context as request_context_module
from hello_agents.api.services.auth import authenticate_request
from hello_agents.api.dependencies import ApplicationServices

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _chat_problem_response = services.chat_problem_response
    _chat_rate_limit_response = services.chat_rate_limit_response
    _execute_chat_turn = services.execute_chat_turn
    _storage = services.storage
    auth_store = services.auth_store
    chat_runtime = services.chat_runtime
    chat_turns = services.chat_turns
    profile_store = services.profile_store

    @app.post("/trading/chat")
    async def trading_chat():
        """
        交易助手对话：body 为 { "message": "...", "user_id"?, "session_id"? }。
        无 session_id 时创建新会话并返回 session_id；有则续写同一会话（多轮上下文）。
        """
        req = request_context_module._current_request.get()
        if req is None:
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "code": "CHAT_SERVICE_UNAVAILABLE",
                    "error": "对话服务暂时不可用，请稍后重试",
                },
            )
        try:
            body = await chat_runtime_module.read_limited_json(req, chat_runtime)
            message = chat_runtime_module.required_message(body, chat_runtime)
            selected_assets = chat_assets_module.parse_selected_assets(
                body.get("selected_assets")
            )
            body_uid = chat_runtime_module.optional_text(body, "user_id")
            session_id_in = chat_runtime_module.optional_text(body, "session_id")
        except chat_runtime_module.ChatRequestProblem as problem:
            return _chat_problem_response(problem)
        auth_session, error = await authenticate_request(
            req.headers, auth_store, services.auth_lookup_timeout_seconds,
        )
        if error is not None:
            return error
        user_id = auth_session["user_id"]
        if body_uid and body_uid != user_id:
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "code": "USER_ID_MISMATCH",
                    "error": "user_id 与登录凭证不一致",
                },
            )
        limited = await _chat_rate_limit_response(req, user_id)
        if limited is not None:
            return limited
        if os.getenv("TRADING_REQUIRE_WALLET", "").lower() in ("1", "true", "yes"):
            prof = await asyncio.to_thread(profile_store.get, user_id)
            if not prof or not (prof.wallet_connections or []):
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "code": "WALLET_REQUIRED",
                        "error": "请先连接钱包后再提问",
                    },
                )
        created_session = False
        session_id: str
        if session_id_in:
            owner = await asyncio.to_thread(_storage.get_session_owner, session_id_in)
            if owner is None:
                return JSONResponse(
                    status_code=404,
                    content={
                        "ok": False,
                        "code": "SESSION_NOT_FOUND",
                        "error": "会话不存在",
                    },
                )
            if owner != user_id:
                return JSONResponse(
                    status_code=403,
                    content={
                        "ok": False,
                        "code": "SESSION_FORBIDDEN",
                        "error": "无权访问该会话",
                    },
                )
            session_id = session_id_in
        else:
            session_id = str(uuid.uuid4())
            await asyncio.to_thread(_storage.create_session, session_id, user_id, title=message[:120])
            created_session = True

        turn_token = chat_turns.acquire(session_id)
        if turn_token is None:
            if created_session:
                await asyncio.to_thread(_storage.delete_session_if_empty, session_id, user_id)
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "code": "CHAT_TURN_IN_PROGRESS",
                    "error": "该会话已有请求正在处理，请等待完成后再试",
                },
            )
        cancelled = threading.Event()
        try:
            result = await asyncio.wait_for(
                _execute_chat_turn(
                    user_id=user_id,
                    message=message,
                    session_id=session_id,
                    selected_assets=selected_assets,
                    cancel_check=cancelled.is_set,
                ),
                timeout=chat_runtime.deadline_seconds,
            )
        except asyncio.TimeoutError as exc:
            cancelled.set()
            logger.warning(
                "chat_turn_deadline_exceeded deadline_seconds=%s",
                chat_runtime.deadline_seconds,
            )
            if created_session:
                await asyncio.to_thread(_storage.delete_session_if_empty, session_id, user_id)
            public_error = chat_runtime_module.public_chat_error(exc)
            return JSONResponse(
                status_code=504,
                content={
                    "ok": False,
                    **{k: v for k, v in public_error.items() if k != "type"},
                },
            )
        except Exception as exc:
            cancelled.set()
            diagnostics_module._log_safe_failure("chat_turn_failed", exc)
            if created_session:
                await asyncio.to_thread(_storage.delete_session_if_empty, session_id, user_id)
            public_error = chat_runtime_module.public_chat_error(exc)
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    **{k: v for k, v in public_error.items() if k != "type"},
                },
            )
        finally:
            chat_turns.release(session_id, turn_token)
        return JSONResponse(content=result)

    @app.post("/trading/chat/stream")
    async def trading_chat_stream():
        """NDJSON 流：输出脱敏执行状态、答案增量和最终结构化结果。"""
        req = request_context_module._current_request.get()
        if req is None:
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "code": "CHAT_SERVICE_UNAVAILABLE",
                    "error": "对话服务暂时不可用，请稍后重试",
                },
            )
        try:
            body = await chat_runtime_module.read_limited_json(req, chat_runtime)
            message = chat_runtime_module.required_message(body, chat_runtime)
            selected_assets = chat_assets_module.parse_selected_assets(
                body.get("selected_assets")
            )
            body_uid = chat_runtime_module.optional_text(body, "user_id")
            session_id_in = chat_runtime_module.optional_text(body, "session_id")
        except chat_runtime_module.ChatRequestProblem as problem:
            return _chat_problem_response(problem)
        auth_session, error = await authenticate_request(
            req.headers, auth_store, services.auth_lookup_timeout_seconds,
        )
        if error is not None:
            return error
        user_id = auth_session["user_id"]
        if body_uid and body_uid != user_id:
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "code": "USER_ID_MISMATCH",
                    "error": "user_id 与登录凭证不一致",
                },
            )
        limited = await _chat_rate_limit_response(req, user_id)
        if limited is not None:
            return limited
        if os.getenv("TRADING_REQUIRE_WALLET", "").lower() in ("1", "true", "yes"):
            prof = await asyncio.to_thread(profile_store.get, user_id)
            if not prof or not (prof.wallet_connections or []):
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "code": "WALLET_REQUIRED",
                        "error": "请先连接钱包后再提问",
                    },
                )

        created_session = False
        if session_id_in:
            owner = await asyncio.to_thread(_storage.get_session_owner, session_id_in)
            if owner is None:
                return JSONResponse(
                    status_code=404,
                    content={
                        "ok": False,
                        "code": "SESSION_NOT_FOUND",
                        "error": "会话不存在",
                    },
                )
            if owner != user_id:
                return JSONResponse(
                    status_code=403,
                    content={
                        "ok": False,
                        "code": "SESSION_FORBIDDEN",
                        "error": "无权访问该会话",
                    },
                )
            session_id = session_id_in
        else:
            session_id = str(uuid.uuid4())
            await asyncio.to_thread(_storage.create_session, session_id, user_id, title=message[:120])
            created_session = True

        turn_token = chat_turns.acquire(session_id)
        if turn_token is None:
            if created_session:
                await asyncio.to_thread(_storage.delete_session_if_empty, session_id, user_id)
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "code": "CHAT_TURN_IN_PROGRESS",
                    "error": "该会话已有请求正在处理，请等待完成后再试",
                },
            )

        events = chat_runtime_module.BoundedEventBuffer(chat_runtime.queue_capacity)
        cancelled = threading.Event()

        async def enqueue(event: Dict[str, Any]) -> None:
            if not cancelled.is_set():
                events.offer(event)

        async def run_turn() -> None:
            try:
                result = await asyncio.wait_for(
                    _execute_chat_turn(
                        user_id=user_id,
                        message=message,
                        session_id=session_id,
                        selected_assets=selected_assets,
                        on_event=enqueue,
                        cancel_check=cancelled.is_set,
                    ),
                    timeout=chat_runtime.deadline_seconds,
                )
                events.close_with({"type": "done", "response": result})
            except asyncio.TimeoutError as exc:
                cancelled.set()
                logger.warning(
                    "streaming_chat_deadline_exceeded deadline_seconds=%s",
                    chat_runtime.deadline_seconds,
                )
                events.close_with(chat_runtime_module.public_chat_error(exc))
            except asyncio.CancelledError:
                cancelled.set()
                raise
            except Exception as exc:
                cancelled.set()
                diagnostics_module._log_safe_failure("streaming_chat_turn_failed", exc)
                events.close_with(chat_runtime_module.public_chat_error(exc))
            finally:
                # Release before awaiting cleanup: a client closes its stream
                # after `done`, which can cancel the cleanup await immediately.
                chat_turns.release(session_id, turn_token)
                if created_session:
                    await asyncio.to_thread(_storage.delete_session_if_empty, session_id, user_id)

        async def event_stream():
            task = asyncio.create_task(run_turn())
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(
                            events.queue.get(), timeout=chat_runtime.heartbeat_seconds
                        )
                    except asyncio.TimeoutError:
                        # Keep proxies alive and make a slow provider visibly different
                        # from a frozen UI. Repeated identical statuses are deduplicated
                        # by the frontend and are not persisted as analysis steps.
                        yield (
                            json.dumps(
                                {
                                    "type": "status",
                                    "message": "上游服务响应较慢，仍在等待；可随时点击停止",
                                },
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                        continue
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                    if event.get("type") in ("done", "error"):
                        break
            finally:
                cancelled.set()
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

        return StreamingResponse(
            event_stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
