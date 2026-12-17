"""Noa memory responsibilities."""

from __future__ import annotations
import asyncio
import logging
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.memory_service as memory_service_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.i18n import t
from hello_agents.api.schemas import (
    MemoryCreateRequest,
    MemoryForgetRequest,
    MemoryListResponse,
    MemoryProposalDismissRequest,
    MemoryUpdateRequest,
    json_body_openapi,
    read_json_dict,
)
from hello_agents.api.services.auth import require_auth_user

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    memory_service = services.memory_service

    @app.get(
        "/memory",
        responses={200: {"model": MemoryListResponse}},
    )
    async def memory_list(
        namespace: str | None = Query(None),
        memory_type: str | None = Query(None),
        status: str = Query("active"),
        limit: int = Query(100, ge=1, le=500),
        user_id: str = Depends(require_auth_user),
    ):
        """List only the authenticated wallet owner's long-term memories."""
        rows = await asyncio.to_thread(
            _storage.list_memories,
            user_id,
            namespace=(namespace or "").strip() or None,
            memory_type=(memory_type or "").strip() or None,
            status=(status or "active").strip(),
            limit=limit,
        )
        return JSONResponse(
            content={
                "ok": True,
                "memories": [
                    memory_service_module.public_memory_item(row) for row in rows
                ],
            }
        )

    @app.post(
        "/memory",
        openapi_extra=json_body_openapi(MemoryCreateRequest),
    )
    async def memory_create(
        req: Request,
        user_id: str = Depends(require_auth_user),
    ):
        """Persist a user-confirmed memory candidate; identity comes from the signed session."""
        body, body_error = await read_json_dict(req, empty_on_invalid_json=True)
        if body_error is not None:
            return body_error
        assert body is not None
        raw_candidates = (
            body.get("candidates") if isinstance(body.get("candidates"), list) else None
        )
        if raw_candidates is None:
            candidate = (
                body.get("candidate")
                if isinstance(body.get("candidate"), dict)
                else body
            )
            raw_candidates = [candidate]
        candidates = [
            candidate for candidate in raw_candidates if isinstance(candidate, dict)
        ]
        if not candidates:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": t("memory.err.missing_candidates")}
            )
        session_id = str(body.get("session_id") or "").strip() or None
        source_message_id_raw = body.get("source_message_id")
        try:
            source_message_id = (
                int(source_message_id_raw)
                if source_message_id_raw is not None
                else None
            )
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": t("memory.err.invalid_source_message_id")},
            )
        if session_id:
            owner = await asyncio.to_thread(_storage.get_session_owner, session_id)
            if owner != user_id:
                return JSONResponse(
                    status_code=403, content={"ok": False, "error": t("memory.err.session_forbidden")}
                )
            if source_message_id is not None and not await asyncio.to_thread(
                _storage.get_message, session_id, source_message_id
            ):
                return JSONResponse(
                    status_code=404, content={"ok": False, "error": t("memory.err.source_message_not_found")}
                )
        try:
            candidates = [
                memory_service.validate_candidate(candidate) for candidate in candidates
            ]
            items = []
            for candidate in candidates:
                item = await asyncio.to_thread(
                    memory_service.store_candidate,
                    user_id,
                    candidate,
                    session_id=session_id,
                    source_message_id=source_message_id,
                )
                items.append(item)
        except ValueError as exc:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": str(exc)}
            )
        memory_update_payload = {
            "action": "stored",
            "title": t("memory.title.stored"),
            "items": items,
            "can_undo": True,
        }
        if session_id and source_message_id is not None:
            await asyncio.to_thread(
                _storage.update_message_meta,
                session_id,
                source_message_id,
                {"memory_update": memory_update_payload},
            )
        return JSONResponse(
            content={
                "ok": True,
                "memory": items[0] if len(items) == 1 else None,
                "memories": items,
                "memory_update": memory_update_payload,
            }
        )

    @app.post(
        "/memory/forget",
        openapi_extra=json_body_openapi(MemoryForgetRequest),
    )
    async def memory_forget_many(
        req: Request,
        user_id: str = Depends(require_auth_user),
    ):
        body, body_error = await read_json_dict(req, empty_on_invalid_json=True)
        if body_error is not None:
            return body_error
        assert body is not None
        namespace = str(body.get("namespace") or "").strip() or None
        query = str(body.get("query") or "").strip() or None
        raw_memory_ids = body.get("memory_ids")
        memory_ids = [
            str(value).strip()
            for value in (raw_memory_ids if isinstance(raw_memory_ids, list) else [])
            if str(value).strip()
        ]
        session_id = str(body.get("session_id") or "").strip() or None
        source_message_id_raw = body.get("source_message_id")
        try:
            source_message_id = (
                int(source_message_id_raw)
                if source_message_id_raw is not None
                else None
            )
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": t("memory.err.invalid_source_message_id")},
            )
        if session_id and await asyncio.to_thread(_storage.get_session_owner, session_id) != user_id:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": t("memory.err.session_forbidden")}
            )
        if not namespace and not query and not memory_ids and not bool(body.get("all")):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": t("memory.err.missing_forget_scope")}
            )
        if memory_ids:
            def _forget_by_ids() -> int:
                return sum(
                    1
                    for memory_id in memory_ids
                    if _storage.forget_memory(user_id, memory_id)
                )

            count = await asyncio.to_thread(_forget_by_ids)
        else:
            count = await asyncio.to_thread(
                _storage.forget_memories, user_id, namespace=namespace, query=query
            )
        memory_update_payload = {
            "action": "forgotten",
            "title": t("memory.title.undone") if memory_ids else t("memory.title.forgotten"),
            "items": [],
            "count": count,
        }
        if session_id and source_message_id is not None:
            await asyncio.to_thread(
                _storage.update_message_meta,
                session_id,
                source_message_id,
                {"memory_update": memory_update_payload},
            )
        return JSONResponse(
            content={
                "ok": True,
                "forgotten": count,
                "memory_update": memory_update_payload,
            }
        )

    @app.post(
        "/memory/proposal-dismiss",
        openapi_extra=json_body_openapi(MemoryProposalDismissRequest),
    )
    async def memory_proposal_dismiss(
        req: Request,
        user_id: str = Depends(require_auth_user),
    ):
        body, body_error = await read_json_dict(req, empty_on_invalid_json=True)
        if body_error is not None:
            return body_error
        assert body is not None
        session_id = str(body.get("session_id") or "").strip()
        source_message_id_raw = body.get("source_message_id")
        if not session_id or source_message_id_raw is None:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": t("memory.err.missing_source_ref")}
            )
        try:
            source_message_id = int(source_message_id_raw)
        except (TypeError, ValueError):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": t("memory.err.invalid_source_message_id")},
            )
        if await asyncio.to_thread(_storage.get_session_owner, session_id) != user_id:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": t("memory.err.session_forbidden")}
            )
        memory_update_payload = {
            "action": "rejected",
            "title": t("memory.title.dismissed"),
            "items": [],
        }
        updated = await asyncio.to_thread(
            _storage.update_message_meta,
            session_id,
            source_message_id,
            {"memory_update": memory_update_payload},
        )
        if not updated:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": t("memory.err.source_message_not_found")}
            )
        return JSONResponse(
            content={"ok": True, "memory_update": memory_update_payload}
        )

    @app.get("/memory/context-preview")
    async def memory_context_preview(
        q: str = Query(""),
        token_budget: int = Query(2_000, ge=256, le=16_000),
        user_id: str = Depends(require_auth_user),
    ):
        """Explain which memories would be recalled, without exposing another wallet's data."""
        recalled = await asyncio.to_thread(
            memory_service.build_context,
            user_id,
            q,
            token_budget=token_budget,
        )
        return JSONResponse(
            content={
                "ok": True,
                "memories": [
                    memory_service_module.public_memory_item(item)
                    for item in recalled.get("memories") or []
                ],
                "events": recalled.get("events") or [],
                "estimated_tokens": recalled.get("estimated_tokens") or 0,
                "prompt": recalled.get("prompt") or "",
            }
        )

    @app.patch(
        "/memory/{memory_id}",
        openapi_extra=json_body_openapi(MemoryUpdateRequest),
    )
    async def memory_update(
        req: Request,
        memory_id: str,
        user_id: str = Depends(require_auth_user),
    ):
        body, body_error = await read_json_dict(req, empty_on_invalid_json=True)
        if body_error is not None:
            return body_error
        assert body is not None
        content = body.get("content")
        if content is not None and memory_service.contains_sensitive_material(
            str(content)
        ):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": t("memory.err.sensitive_short")}
            )
        if content is not None and not str(content).strip():
            return JSONResponse(
                status_code=400, content={"ok": False, "error": t("memory.err.empty_content")}
            )
        importance = None
        if body.get("importance") is not None:
            try:
                importance = float(body["importance"])
            except (TypeError, ValueError):
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": t("memory.err.importance_numeric")},
                )
            if not 0 <= importance <= 1:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": t("memory.err.importance_range")},
                )
        item = await asyncio.to_thread(
            _storage.update_memory,
            user_id,
            memory_id,
            content=str(content).strip() if content is not None else None,
            structured_value=body.get("structured_value")
            if isinstance(body.get("structured_value"), dict)
            else None,
            importance=importance,
            expires_at=str(body.get("expires_at"))
            if body.get("expires_at") is not None
            else None,
        )
        if not item:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": t("memory.err.not_found")}
            )
        return JSONResponse(
            content={
                "ok": True,
                "memory": memory_service_module.public_memory_item(item),
            }
        )

    @app.delete("/memory/{memory_id}")
    async def memory_delete(
        memory_id: str,
        user_id: str = Depends(require_auth_user),
    ):
        deleted = await asyncio.to_thread(_storage.forget_memory, user_id, memory_id)
        if not deleted:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": t("memory.err.not_found")}
            )
        return JSONResponse(
            content={"ok": True, "deleted": True, "memory_id": memory_id}
        )

    return app
