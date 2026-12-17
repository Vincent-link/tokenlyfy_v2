"""Memory persistence."""

from __future__ import annotations
import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import delete, insert, or_, select, text, update
from hello_agents.infrastructure.database import (
    Repository,
    dialect_insert,
    is_postgres_conn,
    run_sql,
)
from hello_agents.infrastructure.tables import (
    memory_events,
    session_summaries,
    user_memories,
)
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


class MemoryRepository(Repository):
    def get_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        stmt = select(session_summaries).where(
            session_summaries.c.session_id == session_id
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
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
            stmt = dialect_insert(conn, session_summaries).values(
                session_id=session_id,
                summary=summary,
                state_json=json.dumps(state or {}, ensure_ascii=False),
                summarized_through_message_id=int(summarized_through_message_id),
                token_count=int(token_count),
                version=int(version),
                updated_at=now,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[session_summaries.c.session_id],
                set_={
                    "summary": stmt.excluded.summary,
                    "state_json": stmt.excluded.state_json,
                    "summarized_through_message_id": stmt.excluded.summarized_through_message_id,
                    "token_count": stmt.excluded.token_count,
                    "version": stmt.excluded.version,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            conn.execute(stmt)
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
                    select(user_memories)
                    .where(
                        user_memories.c.owner_id == owner_id,
                        user_memories.c.namespace == namespace,
                        user_memories.c.memory_type == memory_type,
                        user_memories.c.memory_key == memory_key,
                        user_memories.c.content == content,
                        user_memories.c.status == "active",
                    )
                    .order_by(user_memories.c.updated_at.desc())
                    .limit(1)
                ).fetchone()
                if duplicate:
                    conn.execute(
                        update(user_memories)
                        .where(user_memories.c.id == duplicate["id"])
                        .values(updated_at=now, last_used_at=now)
                    )
                    conn.commit()
                    result = self._decode_memory_row(duplicate)
                    result["deduplicated"] = True
                    return result
                conn.execute(
                    update(user_memories)
                    .where(
                        user_memories.c.owner_id == owner_id,
                        user_memories.c.namespace == namespace,
                        user_memories.c.memory_type == memory_type,
                        user_memories.c.memory_key == memory_key,
                        user_memories.c.status == "active",
                    )
                    .values(status="superseded", updated_at=now)
                )
            conn.execute(
                insert(user_memories).values(
                    id=memory_id,
                    owner_id=owner_id,
                    namespace=namespace,
                    memory_type=memory_type,
                    memory_key=memory_key,
                    content=content,
                    structured_value=json.dumps(
                        structured_value or {}, ensure_ascii=False
                    ),
                    asset_symbol=asset_symbol,
                    asset_mint=asset_mint,
                    source_session_id=source_session_id,
                    source_message_id=source_message_id,
                    confidence=float(confidence),
                    importance=float(importance),
                    status="active",
                    created_at=now,
                    updated_at=now,
                    expires_at=expires_at,
                    last_used_at=None,
                )
            )
            row = conn.execute(
                select(user_memories).where(user_memories.c.id == memory_id)
            ).fetchone()
            conn.commit()
        return self._decode_memory_row(row) if row else {}

    def get_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        stmt = select(user_memories).where(
            user_memories.c.id == memory_id,
            user_memories.c.owner_id == owner_id,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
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
        conditions: List[Any] = [user_memories.c.owner_id == owner_id]
        if namespace:
            conditions.append(user_memories.c.namespace == namespace)
        if memory_type:
            conditions.append(user_memories.c.memory_type == memory_type)
        if status:
            conditions.append(user_memories.c.status == status)
        if status == "active":
            now = _utc_now_iso()
            conditions.append(
                or_(
                    user_memories.c.expires_at.is_(None),
                    user_memories.c.expires_at > now,
                )
            )
        stmt = (
            select(user_memories)
            .where(*conditions)
            .order_by(
                user_memories.c.importance.desc(),
                user_memories.c.updated_at.desc(),
            )
            .limit(max(1, min(int(limit), 500)))
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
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
        limit_val = max(1, min(int(limit), 200))
        now = _utc_now_iso()
        ns_clause = " AND m.namespace = :namespace" if namespace else ""
        rows: List[Any] = []
        with self.connect() as conn:
            if is_postgres_conn(conn):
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
                    pg_query = " | ".join(pg_tokens)
                    ts_expr = (
                        "to_tsvector('simple', coalesce(m.content, '') || ' ' || "
                        "coalesce(m.memory_key, '') || ' ' || "
                        "coalesce(m.asset_symbol, '') || ' ' || "
                        "coalesce(m.asset_mint, ''))"
                    )
                    stmt = text(
                        f"""
                        SELECT m.*, ts_rank({ts_expr}, to_tsquery('simple', CAST(:pg_query AS TEXT))) AS rank
                        FROM user_memories m
                        WHERE {ts_expr} @@ to_tsquery('simple', CAST(:pg_query AS TEXT))
                          AND m.owner_id = :owner_id
                          AND m.status = 'active'
                          AND (m.expires_at IS NULL OR m.expires_at > :now)
                          {ns_clause}
                        ORDER BY rank DESC, m.importance DESC
                        LIMIT :limit
                        """
                    )
                    pg_params: Dict[str, Any] = {
                        "pg_query": pg_query,
                        "owner_id": owner_id,
                        "now": now,
                        "limit": limit_val,
                    }
                    if namespace:
                        pg_params["namespace"] = namespace
                    try:
                        rows = run_sql(conn, stmt, pg_params).fetchall()
                    except Exception:
                        rows = []
            else:
                stmt = text(
                    f"""
                    SELECT m.*, bm25(user_memories_fts) AS rank
                    FROM user_memories_fts
                    JOIN user_memories m ON m.rowid = user_memories_fts.rowid
                    WHERE user_memories_fts MATCH :match_query
                      AND m.owner_id = :owner_id
                      AND m.status = 'active'
                      AND (m.expires_at IS NULL OR m.expires_at > :now)
                      {ns_clause}
                    ORDER BY rank ASC, m.importance DESC
                    LIMIT :limit
                    """
                )
                sqlite_params: Dict[str, Any] = {
                    "match_query": match_query,
                    "owner_id": owner_id,
                    "now": now,
                    "limit": limit_val,
                }
                if namespace:
                    sqlite_params["namespace"] = namespace
                try:
                    rows = run_sql(conn, stmt, sqlite_params).fetchall()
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
        values: Dict[str, Any] = {"updated_at": _utc_now_iso()}
        if content is not None:
            values["content"] = content
        if structured_value is not None:
            values["structured_value"] = json.dumps(
                structured_value, ensure_ascii=False
            )
        if importance is not None:
            values["importance"] = float(importance)
        if expires_at is not None:
            values["expires_at"] = expires_at or None
        stmt = (
            update(user_memories)
            .where(
                user_memories.c.id == memory_id,
                user_memories.c.owner_id == owner_id,
            )
            .values(**values)
        )
        with self.connect() as conn:
            conn.execute(stmt)
            conn.commit()
        return self.get_memory(owner_id, memory_id)

    def forget_memory(self, owner_id: str, memory_id: str) -> bool:
        stmt = (
            update(user_memories)
            .where(
                user_memories.c.id == memory_id,
                user_memories.c.owner_id == owner_id,
                user_memories.c.status == "active",
            )
            .values(status="deleted", updated_at=_utc_now_iso())
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
            conn.commit()
        return cursor.rowcount > 0

    def forget_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        query: Optional[str] = None,
    ) -> int:
        now = _utc_now_iso()
        with self.connect() as conn:
            conditions: List[Any] = [
                user_memories.c.owner_id == owner_id,
                user_memories.c.status == "active",
            ]
            if namespace:
                conditions.append(user_memories.c.namespace == namespace)
            if query:
                escaped = (
                    str(query)
                    .replace("\\", "\\\\")
                    .replace("%", "\\%")
                    .replace("_", "\\_")
                )
                pattern = f"%{escaped}%"
                if is_postgres_conn(conn):
                    conditions.append(
                        or_(
                            user_memories.c.content.ilike(pattern, escape="\\"),
                            user_memories.c.memory_key.ilike(pattern, escape="\\"),
                            user_memories.c.asset_symbol.ilike(pattern, escape="\\"),
                        )
                    )
                else:
                    conditions.append(
                        or_(
                            user_memories.c.content.like(pattern, escape="\\"),
                            user_memories.c.memory_key.like(pattern, escape="\\"),
                            user_memories.c.asset_symbol.like(pattern, escape="\\"),
                        )
                    )
            stmt = (
                update(user_memories)
                .where(*conditions)
                .values(status="deleted", updated_at=now)
            )
            cursor = conn.execute(stmt)
            conn.commit()
        return int(cursor.rowcount)

    def touch_memories(
        self,
        owner_id: str,
        memory_ids: List[str],
        *,
        min_interval_seconds: int = 0,
    ) -> None:
        ids = list(dict.fromkeys(item for item in memory_ids if item))
        if not ids:
            return
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        cutoff = (
            (now_dt - timedelta(seconds=int(min_interval_seconds))).isoformat()
            if min_interval_seconds > 0
            else None
        )
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                conditions: List[Any] = [
                    user_memories.c.owner_id == owner_id,
                    user_memories.c.id.in_(chunk),
                ]
                if cutoff is not None:
                    conditions.append(
                        or_(
                            user_memories.c.last_used_at.is_(None),
                            user_memories.c.last_used_at <= cutoff,
                        )
                    )
                stmt = (
                    update(user_memories)
                    .where(*conditions)
                    .values(last_used_at=now)
                )
                conn.execute(stmt)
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
            insert_stmt = (
                dialect_insert(conn, memory_events)
                .values(
                    id=event_id,
                    owner_id=owner_id,
                    namespace=namespace,
                    event_type=event_type,
                    event_key=event_key,
                    payload=json.dumps(payload or {}, ensure_ascii=False),
                    session_id=session_id,
                    transaction_signature=transaction_signature,
                    occurred_at=timestamp,
                    expires_at=expires_at,
                )
                .on_conflict_do_nothing()
            )
            conn.execute(insert_stmt)
            if event_key:
                row = conn.execute(
                    select(memory_events).where(
                        memory_events.c.owner_id == owner_id,
                        memory_events.c.namespace == namespace,
                        memory_events.c.event_key == event_key,
                    )
                ).fetchone()
            else:
                row = conn.execute(
                    select(memory_events).where(memory_events.c.id == event_id)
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
        now = _utc_now_iso()
        conditions: List[Any] = [
            memory_events.c.owner_id == owner_id,
            or_(
                memory_events.c.expires_at.is_(None),
                memory_events.c.expires_at > now,
            ),
        ]
        if namespace:
            conditions.append(memory_events.c.namespace == namespace)
        if event_type:
            conditions.append(memory_events.c.event_type == event_type)
        stmt = (
            select(memory_events)
            .where(*conditions)
            .order_by(memory_events.c.occurred_at.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            try:
                data["payload"] = json.loads(data.get("payload") or "{}")
            except Exception:
                data["payload"] = {}
            out.append(data)
        return out
