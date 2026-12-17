"""Noa chat endpoints with deduplicated request preparation and streaming turn lifecycle."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
import os
import threading
import uuid
from typing import Any, Dict, List

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

import hello_agents.api.chat_assets as chat_assets_module
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.diagnostics as diagnostics_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.i18n import get_locale, t
from hello_agents.api.schemas import (
    ChatTurnRequest,
    ChatTurnResponse,
    json_body_openapi,
)
from hello_agents.api.services.auth import authenticate_request

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _PreparedChatTurn:
    user_id: str
    message: str
    selected_assets: List[Dict[str, Any]]
    session_id: str
    created_session: bool
    turn_token: str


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

    async def _prepare_chat_turn(
        request: Request,
    ) -> tuple[_PreparedChatTurn | None, JSONResponse | None]:
        """Validate body, authenticate user, apply rate limits, verify/create session, and lock turn."""
        if request is None:
            return None, JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "code": "CHAT_SERVICE_UNAVAILABLE",
                    "error": t("error.chat_service_unavailable"),
                },
            )
        try:
            body = await chat_runtime_module.read_limited_json(request, chat_runtime)
            message = chat_runtime_module.required_message(body, chat_runtime)
            selected_assets = chat_assets_module.parse_selected_assets(
                body.get("selected_assets")
            )
            body_uid = chat_runtime_module.optional_text(body, "user_id")
            session_id_in = chat_runtime_module.optional_text(body, "session_id")
        except chat_runtime_module.ChatRequestProblem as problem:
            return None, _chat_problem_response(problem)

        auth_session, error = await authenticate_request(
            request.headers,
            auth_store,
            services.auth_lookup_timeout_seconds,
        )
        if error is not None or auth_session is None:
            return None, error
        user_id = auth_session["user_id"]
        if body_uid and body_uid != user_id:
            return None, JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "code": "USER_ID_MISMATCH",
                    "error": t("error.user_id_mismatch"),
                },
            )

        limited = await _chat_rate_limit_response(request, user_id)
        if limited is not None:
            return None, limited

        if os.getenv("TRADING_REQUIRE_WALLET", "").lower() in ("1", "true", "yes"):
            prof = await asyncio.to_thread(profile_store.get, user_id)
            if not prof or not (prof.wallet_connections or []):
                return None, JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "code": "WALLET_REQUIRED",
                        "error": t("error.wallet_required"),
                    },
                )

        created_session = False
        if session_id_in:
            owner = await asyncio.to_thread(_storage.get_session_owner, session_id_in)
            if owner is None:
                return None, JSONResponse(
                    status_code=404,
                    content={
                        "ok": False,
                        "code": "SESSION_NOT_FOUND",
                        "error": t("error.session_not_found"),
                    },
                )
            if owner != user_id:
                return None, JSONResponse(
                    status_code=403,
                    content={
                        "ok": False,
                        "code": "SESSION_FORBIDDEN",
                        "error": t("error.session_forbidden"),
                    },
                )
            session_id = session_id_in
        else:
            session_id = str(uuid.uuid4())
            await asyncio.to_thread(
                _storage.create_session, session_id, user_id, title=message[:120]
            )
            created_session = True

        try:
            turn_token = await chat_runtime_module.acquire_turn_lock(chat_turns, session_id)
        except chat_runtime_module.TurnLockUnavailableError:
            if created_session:
                await asyncio.to_thread(
                    _storage.delete_session_if_empty, session_id, user_id
                )
            return None, JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "code": "TURN_LOCK_UNAVAILABLE",
                    "error": t("error.turn_lock_unavailable"),
                    "retryable": True,
                },
            )
        if turn_token is None:
            if created_session:
                await asyncio.to_thread(
                    _storage.delete_session_if_empty, session_id, user_id
                )
            return None, JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "code": "CHAT_TURN_IN_PROGRESS",
                    "error": t("error.chat_turn_in_progress"),
                },
            )

        return (
            _PreparedChatTurn(
                user_id=user_id,
                message=message,
                selected_assets=selected_assets,
                session_id=session_id,
                created_session=created_session,
                turn_token=turn_token,
            ),
            None,
        )

    @app.post(
        "/trading/chat",
        openapi_extra=json_body_openapi(ChatTurnRequest),
        responses={200: {"model": ChatTurnResponse}},
    )
    async def trading_chat(request: Request):
        """交易助手对话：body 为 { "message": "...", "user_id"?, "session_id"? }。"""
        prepared, error_response = await _prepare_chat_turn(request)
        if error_response is not None or prepared is None:
            return error_response

        cancelled = threading.Event()

        async def _release_turn_safe() -> None:
            try:
                await chat_runtime_module.release_turn_lock(
                    chat_turns, prepared.session_id, prepared.turn_token
                )
            except Exception as exc:
                diagnostics_module._log_safe_failure("chat_turn_release_failed", exc)

        async def _cleanup_empty_session_safe() -> None:
            if not prepared.created_session:
                return
            try:
                await asyncio.to_thread(
                    _storage.delete_session_if_empty,
                    prepared.session_id,
                    prepared.user_id,
                )
            except Exception as exc:
                diagnostics_module._log_safe_failure("chat_empty_session_cleanup_failed", exc)

        try:
            result = await asyncio.wait_for(
                _execute_chat_turn(
                    user_id=prepared.user_id,
                    message=prepared.message,
                    session_id=prepared.session_id,
                    selected_assets=prepared.selected_assets,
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
            await _cleanup_empty_session_safe()
            public_error = chat_runtime_module.public_chat_error(exc)
            return JSONResponse(
                status_code=504,
                content={
                    "ok": False,
                    **{k: v for k, v in public_error.items() if k != "type"},
                },
            )
        except asyncio.CancelledError:
            cancelled.set()
            cleanup_task = asyncio.create_task(_cleanup_empty_session_safe())
            try:
                await asyncio.shield(cleanup_task)
            except asyncio.CancelledError:
                pass
            raise
        except Exception as exc:
            cancelled.set()
            diagnostics_module._log_safe_failure("chat_turn_failed", exc)
            await _cleanup_empty_session_safe()
            public_error = chat_runtime_module.public_chat_error(exc)
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    **{k: v for k, v in public_error.items() if k != "type"},
                },
            )
        finally:
            cancelled.set()
            release_task = asyncio.create_task(_release_turn_safe())
            try:
                await asyncio.shield(release_task)
            except asyncio.CancelledError:
                pass
        return JSONResponse(content=result)

    @app.post(
        "/trading/chat/stream",
        openapi_extra=json_body_openapi(ChatTurnRequest),
    )
    async def trading_chat_stream(request: Request):
        """NDJSON 流：输出脱敏执行状态、答案增量和最终结构化结果。"""
        prepared, error_response = await _prepare_chat_turn(request)
        if error_response is not None or prepared is None:
            return error_response

        events = chat_runtime_module.BoundedEventBuffer(chat_runtime.queue_capacity)
        cancelled = threading.Event()

        async def enqueue(event: Dict[str, Any]) -> None:
            if not cancelled.is_set():
                events.offer(event)

        async def _release_turn_safe() -> None:
            try:
                await chat_runtime_module.release_turn_lock(
                    chat_turns, prepared.session_id, prepared.turn_token
                )
            except Exception as exc:
                diagnostics_module._log_safe_failure("chat_turn_release_failed", exc)

        async def _cleanup_empty_session_safe() -> None:
            if not prepared.created_session:
                return
            try:
                await asyncio.to_thread(
                    _storage.delete_session_if_empty,
                    prepared.session_id,
                    prepared.user_id,
                )
            except Exception as exc:
                diagnostics_module._log_safe_failure("chat_empty_session_cleanup_failed", exc)

        async def run_turn() -> None:
            try:
                if await request.is_disconnected():
                    cancelled.set()
                    return
                result = await asyncio.wait_for(
                    _execute_chat_turn(
                        user_id=prepared.user_id,
                        message=prepared.message,
                        session_id=prepared.session_id,
                        selected_assets=prepared.selected_assets,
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
                # Offload lock release (which may call Redis) off the event loop
                # and shield it so closing the client stream right after `done`
                # cannot cancel lock cleanup.
                release_task = asyncio.create_task(_release_turn_safe())
                try:
                    await asyncio.shield(release_task)
                except asyncio.CancelledError:
                    pass
                if prepared.created_session:
                    cleanup_task = asyncio.create_task(_cleanup_empty_session_safe())
                    try:
                        await asyncio.shield(cleanup_task)
                    except asyncio.CancelledError:
                        pass

        locale = get_locale()

        # Start the turn task immediately so even if the client disconnects
        # before ASGI starts iterating `event_stream()`, `run_turn()` still
        # executes its `finally:` block and releases `chat_turns`.
        task = asyncio.create_task(run_turn())

        async def event_stream():
            completed_normally = False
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
                        event = {
                            "type": "status",
                            "message": t("status.heartbeat", locale=locale),
                        }
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                    if event.get("type") in {"done", "error"}:
                        completed_normally = True
                        break
            except (asyncio.CancelledError, GeneratorExit):
                cancelled.set()
                task.cancel()
                raise
            finally:
                if not completed_normally and not task.done():
                    cancelled.set()
                    task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

        return StreamingResponse(
            event_stream(),
            media_type="application/x-ndjson",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return app
