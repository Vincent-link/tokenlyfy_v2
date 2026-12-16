"""Sessions persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from hello_agents.infrastructure.database import Repository, acquire_write_lock
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


class SessionsRepository(Repository):
    def get_session_owner(self, session_id: str) -> Optional[str]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT user_id FROM chat_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return row["user_id"] if row else None

    def create_session(self, session_id: str, user_id: str, title: str = "") -> None:
        now = _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO chat_sessions (session_id, user_id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, user_id, title or "", now, now),
            )
            conn.commit()

    def touch_session(self, session_id: str) -> None:
        now = _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            conn.commit()

    def list_messages(self, session_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, meta, created_at FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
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
                cursor = conn.execute(
                    "INSERT INTO chat_messages (session_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                    (session_id, role, content, meta, now),
                )
                inserted.append(int(cursor.lastrowid))
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            conn.commit()
        return inserted

    def append_post_swap_follow_up_once(
        self, session_id: str, request_id: str, content: str, suggestions: list,
    ) -> Dict[str, Any]:
        """A confirmed intent has one follow-up per conversation, including retries."""
        now = _utc_now_iso()
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            rows = conn.execute(
                "SELECT id, content, meta FROM chat_messages WHERE session_id = ? AND role = 'assistant'",
                (session_id,),
            )
            for row in rows:
                try:
                    meta = json.loads(row["meta"] or "{}")
                except (TypeError, ValueError):
                    continue
                if isinstance(meta, dict) and meta.get("post_swap_request_id") == request_id:
                    return {"id": row["id"], "reply": row["content"], "suggestions": meta.get("quick_actions", [])}
            meta = {"follow_up": True, "post_swap_request_id": request_id, "quick_actions": suggestions}
            cursor = conn.execute(
                "INSERT INTO chat_messages (session_id, role, content, meta, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                (session_id, content, json.dumps(meta, ensure_ascii=False), now),
            )
            conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
            conn.commit()
            return {"id": int(cursor.lastrowid), "reply": content, "suggestions": suggestions}

    def append_trade_status_once(
        self, session_id: str, content: str, status: Dict[str, Any]
    ) -> bool:
        """Polling the same intent must not append duplicate messages or memories."""
        now = _utc_now_iso()
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            if status.get("request_id"):
                rows = conn.execute(
                    "SELECT meta FROM chat_messages WHERE session_id = ? AND role = 'assistant' ORDER BY id DESC",
                    (session_id,),
                )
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
                "INSERT INTO chat_messages (session_id, role, content, meta, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                (
                    session_id,
                    content,
                    json.dumps({"trade_status": status}, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?",
                (now, session_id),
            )
            conn.commit()
            return True

    def get_message(self, session_id: str, message_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, session_id, role, content, meta, created_at FROM chat_messages WHERE id = ? AND session_id = ?",
                (int(message_id), session_id),
            ).fetchone()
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
        with self.connect() as conn:
            acquire_write_lock(conn, f"session:{session_id}")
            row = conn.execute(
                """
                SELECT role, meta
                FROM chat_messages
                WHERE id = ? AND session_id = ?
                """,
                (int(message_id), session_id),
            ).fetchone()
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
                "UPDATE chat_messages SET meta = ? WHERE id = ? AND session_id = ?",
                (json.dumps(meta, ensure_ascii=False), int(message_id), session_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def list_sessions(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        bounded_limit = max(1, min(int(limit), 200))
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT s.session_id, s.title, s.created_at, s.updated_at
                FROM chat_sessions AS s
                WHERE s.user_id = ?
                  AND EXISTS (
                      SELECT 1 FROM chat_messages AS m WHERE m.session_id = s.session_id
                  )
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (user_id, bounded_limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_session_if_empty(self, session_id: str, user_id: str) -> bool:
        """删除失败请求遗留的空壳会话；已有任何消息时绝不删除。"""
        with self.connect() as conn:
            cursor = conn.execute(
                """
                DELETE FROM chat_sessions
                WHERE session_id = ? AND user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM chat_messages WHERE chat_messages.session_id = chat_sessions.session_id
                  )
                """,
                (session_id, user_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def count_messages(self, session_id: str) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM chat_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def list_recent_user_messages(self, user_id: str, limit: int = 40) -> List[str]:
        """推荐去重用：只读取该用户最近发送的文本，不暴露其它会话。"""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.content
                FROM chat_messages m
                JOIN chat_sessions s ON s.session_id = m.session_id
                WHERE s.user_id = ? AND m.role = 'user'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (user_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [
            str(row["content"] or "")
            for row in rows
            if str(row["content"] or "").strip()
        ]
