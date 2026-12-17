"""Sessions persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import delete, exists, func, insert, select, update
from hello_agents.infrastructure.database import (
    Repository,
    acquire_write_lock,
    dialect_insert,
)
from hello_agents.infrastructure.tables import chat_messages, chat_sessions
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


class SessionsRepository(Repository):
    def get_session_owner(self, session_id: str) -> Optional[str]:
        stmt = select(chat_sessions.c.user_id).where(
            chat_sessions.c.session_id == session_id
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        return str(row["user_id"]) if row else None

    def create_session(self, session_id: str, user_id: str, title: str = "") -> None:
        now = _utc_now_iso()
        with self.connect() as conn:
            stmt = (
                dialect_insert(conn, chat_sessions)
                .values(
                    session_id=session_id,
                    user_id=user_id,
                    title=title or "",
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing()
            )
            conn.execute(stmt)
            conn.commit()

    def touch_session(self, session_id: str) -> None:
        now = _utc_now_iso()
        stmt = (
            update(chat_sessions)
            .where(chat_sessions.c.session_id == session_id)
            .values(updated_at=now)
        )
        with self.connect() as conn:
            conn.execute(stmt)
            conn.commit()

    def list_messages(
        self,
        session_id: str,
        *,
        limit: Optional[int] = None,
        after_id: Optional[int] = None,
        before_id: Optional[int] = None,
        latest: bool = False,
    ) -> List[Dict[str, Any]]:
        stmt = select(
            chat_messages.c.id,
            chat_messages.c.role,
            chat_messages.c.content,
            chat_messages.c.meta,
            chat_messages.c.created_at,
        ).where(chat_messages.c.session_id == session_id)
        if after_id is not None:
            stmt = stmt.where(chat_messages.c.id > int(after_id))
        if before_id is not None:
            stmt = stmt.where(chat_messages.c.id < int(before_id))
        reverse_rows = False
        if limit is not None:
            capped = max(1, min(int(limit), 2000))
            if latest or (before_id is not None and after_id is None):
                reverse_rows = True
                stmt = stmt.order_by(chat_messages.c.id.desc()).limit(capped)
            else:
                stmt = stmt.order_by(chat_messages.c.id.asc()).limit(capped)
        else:
            stmt = stmt.order_by(chat_messages.c.id.asc())
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        if reverse_rows:
            rows = list(reversed(rows))
        out: List[Dict[str, Any]] = []
        for r in rows:
            item: Dict[str, Any] = {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            raw = r["meta"]
            if raw:
                try:
                    item["meta"] = json.loads(raw)
                except Exception:
                    item["meta"] = None
            else:
                item["meta"] = None
            out.append(item)
        return out

    def append_messages(
        self,
        session_id: str,
        pairs: List[Tuple[str, str, Optional[str]]],
    ) -> List[int]:
        """pairs: (role, content, meta_json_or_none)。meta 用于助手气泡 UI（quick_actions、deposit_card、swap_intent、trade_status）。"""
        now = _utc_now_iso()
        inserted: List[int] = []
        with self.connect() as conn:
            for tup in pairs:
                role = tup[0]
                content = tup[1]
                meta = tup[2] if len(tup) > 2 else None
                row = conn.execute(
                    insert(chat_messages)
                    .values(
                        session_id=session_id,
                        role=role,
                        content=content,
                        meta=meta,
                        created_at=now,
                    )
                    .returning(chat_messages.c.id)
                ).fetchone()
                inserted.append(int(row["id"]))
            conn.execute(
                update(chat_sessions)
                .where(chat_sessions.c.session_id == session_id)
                .values(updated_at=now)
            )
            conn.commit()
        return inserted

    def append_post_swap_follow_up_once(
        self,
        session_id: str,
        request_id: str,
        content: str,
        suggestions: list,
    ) -> Dict[str, Any]:
        """A confirmed intent has one follow-up per conversation, including retries."""
        now = _utc_now_iso()
        select_stmt = select(
            chat_messages.c.id, chat_messages.c.content, chat_messages.c.meta
        ).where(
            chat_messages.c.session_id == session_id,
            chat_messages.c.role == "assistant",
        )
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            rows = conn.execute(select_stmt).fetchall()
            for row in rows:
                try:
                    meta = json.loads(row["meta"] or "{}")
                except (TypeError, ValueError):
                    continue
                if (
                    isinstance(meta, dict)
                    and meta.get("post_swap_request_id") == request_id
                ):
                    return {
                        "id": row["id"],
                        "reply": row["content"],
                        "suggestions": meta.get("quick_actions", []),
                    }
            meta = {
                "follow_up": True,
                "post_swap_request_id": request_id,
                "quick_actions": suggestions,
            }
            inserted_row = conn.execute(
                insert(chat_messages)
                .values(
                    session_id=session_id,
                    role="assistant",
                    content=content,
                    meta=json.dumps(meta, ensure_ascii=False),
                    created_at=now,
                )
                .returning(chat_messages.c.id)
            ).fetchone()
            conn.execute(
                update(chat_sessions)
                .where(chat_sessions.c.session_id == session_id)
                .values(updated_at=now)
            )
            conn.commit()
            return {
                "id": int(inserted_row["id"]),
                "reply": content,
                "suggestions": suggestions,
            }

    def append_trade_status_once(
        self, session_id: str, content: str, status: Dict[str, Any]
    ) -> bool:
        """Polling the same intent must not append duplicate messages or memories."""
        now = _utc_now_iso()
        select_stmt = (
            select(chat_messages.c.meta)
            .where(
                chat_messages.c.session_id == session_id,
                chat_messages.c.role == "assistant",
            )
            .order_by(chat_messages.c.id.desc())
        )
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            if status.get("request_id"):
                rows = conn.execute(select_stmt).fetchall()
                for row in rows:
                    try:
                        previous = (json.loads(row["meta"] or "{}") or {}).get(
                            "trade_status"
                        )
                    except (TypeError, ValueError, AttributeError):
                        continue
                    if (
                        isinstance(previous, dict)
                        and previous.get("request_id") == status["request_id"]
                    ):
                        if previous == status:
                            return False
                        break
            conn.execute(
                insert(chat_messages).values(
                    session_id=session_id,
                    role="assistant",
                    content=content,
                    meta=json.dumps({"trade_status": status}, ensure_ascii=False),
                    created_at=now,
                )
            )
            conn.execute(
                update(chat_sessions)
                .where(chat_sessions.c.session_id == session_id)
                .values(updated_at=now)
            )
            conn.commit()
            return True

    def get_message(self, session_id: str, message_id: int) -> Optional[Dict[str, Any]]:
        stmt = select(
            chat_messages.c.id,
            chat_messages.c.session_id,
            chat_messages.c.role,
            chat_messages.c.content,
            chat_messages.c.meta,
            chat_messages.c.created_at,
        ).where(
            chat_messages.c.id == int(message_id),
            chat_messages.c.session_id == session_id,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["meta"] = json.loads(data.get("meta") or "{}")
        except Exception:
            data["meta"] = {}
        return data

    def update_message_meta(
        self,
        session_id: str,
        message_id: int,
        patch: Dict[str, Any],
    ) -> bool:
        select_stmt = select(chat_messages.c.role, chat_messages.c.meta).where(
            chat_messages.c.id == int(message_id),
            chat_messages.c.session_id == session_id,
        )
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            row = conn.execute(select_stmt).fetchone()
            if not row or row["role"] != "assistant":
                conn.rollback()
                return False
            try:
                existing_meta = json.loads(row["meta"] or "{}")
            except Exception:
                existing_meta = {}
            meta = dict(existing_meta if isinstance(existing_meta, dict) else {})
            meta.update(patch or {})
            cursor = conn.execute(
                update(chat_messages)
                .where(
                    chat_messages.c.id == int(message_id),
                    chat_messages.c.session_id == session_id,
                )
                .values(meta=json.dumps(meta, ensure_ascii=False))
            )
            conn.commit()
        return cursor.rowcount > 0

    def list_sessions(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        bounded_limit = max(1, min(int(limit), 200))
        msg_exists = exists().where(
            chat_messages.c.session_id == chat_sessions.c.session_id
        )
        stmt = (
            select(
                chat_sessions.c.session_id,
                chat_sessions.c.title,
                chat_sessions.c.created_at,
                chat_sessions.c.updated_at,
            )
            .where(chat_sessions.c.user_id == user_id, msg_exists)
            .order_by(chat_sessions.c.updated_at.desc())
            .limit(bounded_limit)
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [dict(r) for r in rows]

    def delete_session_if_empty(self, session_id: str, user_id: str) -> bool:
        """删除失败请求遗留的空壳会话；已有任何消息时绝不删除。"""
        msg_exists = exists().where(
            chat_messages.c.session_id == chat_sessions.c.session_id
        )
        stmt = delete(chat_sessions).where(
            chat_sessions.c.session_id == session_id,
            chat_sessions.c.user_id == user_id,
            ~msg_exists,
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
            conn.commit()
        return cursor.rowcount > 0

    def count_messages(self, session_id: str) -> int:
        stmt = select(func.count().label("c")).where(
            chat_messages.c.session_id == session_id
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        return int(row["c"]) if row else 0

    def list_recent_user_messages(self, user_id: str, limit: int = 40) -> List[str]:
        """推荐去重用：只读取该用户最近发送的文本，不暴露其它会话。"""
        stmt = (
            select(chat_messages.c.content)
            .select_from(
                chat_messages.join(
                    chat_sessions,
                    chat_sessions.c.session_id == chat_messages.c.session_id,
                )
            )
            .where(
                chat_sessions.c.user_id == user_id,
                chat_messages.c.role == "user",
            )
            .order_by(chat_messages.c.id.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [
            str(row["content"] or "")
            for row in rows
            if str(row["content"] or "").strip()
        ]
