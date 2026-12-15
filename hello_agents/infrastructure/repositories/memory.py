"""Memory persistence."""

from __future__ import annotations
import json
import logging
import re
import sqlite3
from typing import Any, Dict, List, Optional
from hello_agents.infrastructure.database import Repository
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


class MemoryRepository(Repository):
    def get_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM session_summaries WHERE session_id = ?", (session_id,)
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["state"] = json.loads(data.pop("state_json") or "{}")
        except Exception:
            data["state"] = {}
            data.pop("state_json", None)
        return data

    def upsert_session_summary(
        self,
        session_id: str,
        *,
        summary: str,
        state: Dict[str, Any],
        summarized_through_message_id: int,
        token_count: int,
        version: int = 1,
    ) -> None:
        now = _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO session_summaries (
                    session_id, summary, state_json, summarized_through_message_id,
                    token_count, version, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    summary = excluded.summary,
                    state_json = excluded.state_json,
                    summarized_through_message_id = excluded.summarized_through_message_id,
                    token_count = excluded.token_count,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    summary,
                    json.dumps(state or {}, ensure_ascii=False),
                    int(summarized_through_message_id),
                    int(token_count),
                    int(version),
                    now,
                ),
            )
            conn.commit()

    @staticmethod
    def _decode_memory_row(row: sqlite3.Row | Dict[str, Any]) -> Dict[str, Any]:
        data = dict(row)
        try:
            data["structured_value"] = json.loads(data.get("structured_value") or "{}")
        except Exception:
            data["structured_value"] = {}
        return data

    def upsert_memory(
        self,
        *,
        memory_id: str,
        owner_id: str,
        namespace: str,
        memory_type: str,
        content: str,
        memory_key: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        asset_symbol: Optional[str] = None,
        asset_mint: Optional[str] = None,
        source_session_id: Optional[str] = None,
        source_message_id: Optional[int] = None,
        confidence: float = 1.0,
        importance: float = 0.5,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self.connect() as conn:
            if memory_key:
                duplicate = conn.execute(
                    """
                    SELECT * FROM user_memories
                    WHERE owner_id = ? AND namespace = ? AND memory_type = ?
                      AND memory_key = ? AND content = ? AND status = 'active'
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (owner_id, namespace, memory_type, memory_key, content),
                ).fetchone()
                if duplicate:
                    conn.execute(
                        "UPDATE user_memories SET updated_at = ?, last_used_at = ? WHERE id = ?",
                        (now, now, duplicate["id"]),
                    )
                    conn.commit()
                    result = self._decode_memory_row(duplicate)
                    result["deduplicated"] = True
                    return result
                conn.execute(
                    """
                    UPDATE user_memories SET status = 'superseded', updated_at = ?
                    WHERE owner_id = ? AND namespace = ? AND memory_type = ?
                      AND memory_key = ? AND status = 'active'
                    """,
                    (now, owner_id, namespace, memory_type, memory_key),
                )
            conn.execute(
                """
                INSERT INTO user_memories (
                    id, owner_id, namespace, memory_type, memory_key, content,
                    structured_value, asset_symbol, asset_mint, source_session_id,
                    source_message_id, confidence, importance, status, created_at,
                    updated_at, expires_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, NULL)
                """,
                (
                    memory_id,
                    owner_id,
                    namespace,
                    memory_type,
                    memory_key,
                    content,
                    json.dumps(structured_value or {}, ensure_ascii=False),
                    asset_symbol,
                    asset_mint,
                    source_session_id,
                    source_message_id,
                    float(confidence),
                    float(importance),
                    now,
                    now,
                    expires_at,
                ),
            )
            row = conn.execute(
                "SELECT * FROM user_memories WHERE id = ?", (memory_id,)
            ).fetchone()
            conn.commit()
        return self._decode_memory_row(row) if row else {}

    def get_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_memories WHERE id = ? AND owner_id = ?",
                (memory_id, owner_id),
            ).fetchone()
        return self._decode_memory_row(row) if row else None

    def list_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        memory_type: Optional[str] = None,
        status: str = "active",
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = ["owner_id = ?"]
        params: List[Any] = [owner_id]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if memory_type:
            clauses.append("memory_type = ?")
            params.append(memory_type)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if status == "active":
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(_utc_now_iso())
        params.append(max(1, min(int(limit), 500)))
        sql = (
            "SELECT * FROM user_memories WHERE "
            + " AND ".join(clauses)
            + " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._decode_memory_row(row) for row in rows]

    def search_memories(
        self,
        owner_id: str,
        query: str,
        *,
        namespace: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        terms = [part for part in str(query or "").replace("\x00", " ").split() if part]
        if not terms:
            return []
        match_query = " OR ".join(
            '"' + term.replace('"', '""') + '"' for term in terms[:20]
        )
        clauses = [
            "m.owner_id = ?",
            "m.status = 'active'",
            "(m.expires_at IS NULL OR m.expires_at > ?)",
        ]
        params: List[Any] = [match_query, owner_id, _utc_now_iso()]
        if namespace:
            clauses.append("m.namespace = ?")
            params.append(namespace)
        params.append(max(1, min(int(limit), 200)))
        rows: List[Any] = []
        is_postgres = getattr(self.database, "dialect", "sqlite") == "postgresql"
        if is_postgres:
            pg_tokens: List[str] = []
            seen_tokens: set[str] = set()
            for term in terms[:20]:
                for token in re.findall(r"[^\W_]+", term):
                    lowered_tok = token.lower()
                    if lowered_tok and lowered_tok not in seen_tokens:
                        seen_tokens.add(lowered_tok)
                        pg_tokens.append(lowered_tok)
                        if len(pg_tokens) >= 20:
                            break
                if len(pg_tokens) >= 20:
                    break
            if pg_tokens:
                pg_clauses = [
                    "m.owner_id = ?",
                    "m.status = 'active'",
                    "(m.expires_at IS NULL OR m.expires_at > ?)",
                ]
                pg_query = " | ".join(pg_tokens)
                pg_params: List[Any] = [pg_query, pg_query, owner_id, _utc_now_iso()]
                if namespace:
                    pg_clauses.append("m.namespace = ?")
                    pg_params.append(namespace)
                pg_params.append(max(1, min(int(limit), 200)))
                ts_expr = (
                    "to_tsvector('simple', coalesce(m.content, '') || ' ' || "
                    "coalesce(m.memory_key, '') || ' ' || "
                    "coalesce(m.asset_symbol, '') || ' ' || "
                    "coalesce(m.asset_mint, ''))"
                )
                try:
                    with self.connect() as conn:
                        rows = conn.execute(
                            f"""
                            SELECT m.*, ts_rank({ts_expr}, to_tsquery('simple', CAST(? AS TEXT))) AS rank
                            FROM user_memories m
                            WHERE {ts_expr} @@ to_tsquery('simple', CAST(? AS TEXT))
                              AND """
                            + " AND ".join(pg_clauses)
                            + " ORDER BY rank DESC, m.importance DESC LIMIT ?",
                            pg_params,
                        ).fetchall()
                except Exception:
                    rows = []
        else:
            try:
                with self.connect() as conn:
                    rows = conn.execute(
                        """
                        SELECT m.*, bm25(user_memories_fts) AS rank
                        FROM user_memories_fts
                        JOIN user_memories m ON m.rowid = user_memories_fts.rowid
                        WHERE user_memories_fts MATCH ? AND """
                        + " AND ".join(clauses)
                        + " ORDER BY rank ASC, m.importance DESC LIMIT ?",
                        params,
                    ).fetchall()
            except sqlite3.OperationalError:
                # FTS is an optimization; correctness is preserved by the bounded scan below.
                rows = []

        results = [self._decode_memory_row(row) for row in rows]
        # unicode61 does not segment every CJK phrase usefully. Merge a bounded substring
        # scan so Chinese memory queries remain correct while FTS handles the common path.
        if len(results) < limit:
            lowered = [term.lower() for term in terms]
            seen = {str(item.get("id")) for item in results}
            for item in self.list_memories(owner_id, namespace=namespace, limit=200):
                if str(item.get("id")) in seen:
                    continue
                haystack = " ".join(
                    str(item.get(key) or "")
                    for key in ("content", "memory_key", "asset_symbol", "asset_mint")
                ).lower()
                if any(term in haystack for term in lowered):
                    results.append(item)
                    seen.add(str(item.get("id")))
                    if len(results) >= limit:
                        break
        return results[:limit]

    def update_memory(
        self,
        owner_id: str,
        memory_id: str,
        *,
        content: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        importance: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        current = self.get_memory(owner_id, memory_id)
        if not current or current.get("status") != "active":
            return None
        fields: List[str] = ["updated_at = ?"]
        params: List[Any] = [_utc_now_iso()]
        if content is not None:
            fields.append("content = ?")
            params.append(content)
        if structured_value is not None:
            fields.append("structured_value = ?")
            params.append(json.dumps(structured_value, ensure_ascii=False))
        if importance is not None:
            fields.append("importance = ?")
            params.append(float(importance))
        if expires_at is not None:
            fields.append("expires_at = ?")
            params.append(expires_at or None)
        params.extend([memory_id, owner_id])
        with self.connect() as conn:
            conn.execute(
                f"UPDATE user_memories SET {', '.join(fields)} WHERE id = ? AND owner_id = ?",
                params,
            )
            conn.commit()
        return self.get_memory(owner_id, memory_id)

    def forget_memory(self, owner_id: str, memory_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE user_memories SET status = 'deleted', updated_at = ?
                WHERE id = ? AND owner_id = ? AND status = 'active'
                """,
                (_utc_now_iso(), memory_id, owner_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def forget_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        query: Optional[str] = None,
    ) -> int:
        clauses = ["owner_id = ?", "status = 'active'"]
        params: List[Any] = [owner_id]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if query:
            escaped = (
                str(query)
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            is_postgres = getattr(self.database, "dialect", "sqlite") == "postgresql"
            like_op = "ILIKE" if is_postgres else "LIKE"
            clauses.append(
                f"(content {like_op} ? ESCAPE '\\' OR memory_key {like_op} ? ESCAPE '\\' OR asset_symbol {like_op} ? ESCAPE '\\')"
            )
            pattern = f"%{escaped}%"
            params.extend([pattern, pattern, pattern])
        params.insert(0, _utc_now_iso())
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE user_memories SET status = 'deleted', updated_at = ? WHERE "
                + " AND ".join(clauses),
                params,
            )
            conn.commit()
        return int(cursor.rowcount)

    def touch_memories(self, owner_id: str, memory_ids: List[str]) -> None:
        ids = [item for item in memory_ids if item]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE user_memories SET last_used_at = ? WHERE owner_id = ? AND id IN ({placeholders})",
                [_utc_now_iso(), owner_id, *ids],
            )
            conn.commit()

    def record_memory_event(
        self,
        *,
        event_id: str,
        owner_id: str,
        namespace: str,
        event_type: str,
        payload: Dict[str, Any],
        event_key: Optional[str] = None,
        session_id: Optional[str] = None,
        transaction_signature: Optional[str] = None,
        occurred_at: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        timestamp = occurred_at or _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO memory_events (
                    id, owner_id, namespace, event_type, event_key, payload,
                    session_id, transaction_signature, occurred_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    owner_id,
                    namespace,
                    event_type,
                    event_key,
                    json.dumps(payload or {}, ensure_ascii=False),
                    session_id,
                    transaction_signature,
                    timestamp,
                    expires_at,
                ),
            )
            if event_key:
                row = conn.execute(
                    "SELECT * FROM memory_events WHERE owner_id = ? AND namespace = ? AND event_key = ?",
                    (owner_id, namespace, event_key),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM memory_events WHERE id = ?", (event_id,)
                ).fetchone()
            conn.commit()
        data = dict(row) if row else {}
        if data:
            try:
                data["payload"] = json.loads(data.get("payload") or "{}")
            except Exception:
                data["payload"] = {}
        return data

    def list_memory_events(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses = ["owner_id = ?", "(expires_at IS NULL OR expires_at > ?)"]
        params: List[Any] = [owner_id, _utc_now_iso()]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        params.append(max(1, min(int(limit), 200)))
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_events WHERE "
                + " AND ".join(clauses)
                + " ORDER BY occurred_at DESC LIMIT ?",
                params,
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            try:
                data["payload"] = json.loads(data.get("payload") or "{}")
            except Exception:
                data["payload"] = {}
            out.append(data)
        return out
