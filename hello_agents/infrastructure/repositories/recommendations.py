"""Recommendations persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional, Sequence
from sqlalchemy import bindparam, select
from hello_agents.infrastructure.database import (
    Repository,
    acquire_write_lock,
    dialect_insert,
)
from hello_agents.infrastructure.tables import (
    prompt_impressions,
    prompt_recommendation_cache,
)
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


def _impression_upsert_stmt(conn: Any) -> Any:
    stmt = dialect_insert(conn, prompt_impressions).values(
        user_id=bindparam("user_id"),
        prompt_id=bindparam("prompt_id"),
        shown_at=bindparam("shown_at"),
        show_count=1,
    )
    return stmt.on_conflict_do_update(
        index_elements=[
            prompt_impressions.c.user_id,
            prompt_impressions.c.prompt_id,
        ],
        set_={
            "shown_at": stmt.excluded.shown_at,
            "show_count": prompt_impressions.c.show_count + 1,
        },
    )


class RecommendationsRepository(Repository):
    def __init__(self, database, *, select_batch):
        super().__init__(database)
        self.select_batch = select_batch

    def get_prompt_recommendation_cache(
        self,
        user_id: str,
        context_hash: str,
        *,
        now: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        current = now or _utc_now_iso()
        stmt = select(prompt_recommendation_cache).where(
            prompt_recommendation_cache.c.user_id == user_id,
            prompt_recommendation_cache.c.context_hash == context_hash,
            prompt_recommendation_cache.c.expires_at > current,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["prompts"] = json.loads(data.pop("prompts_json") or "[]")
        except Exception:
            data["prompts"] = []
            data.pop("prompts_json", None)
        return data

    def set_prompt_recommendation_cache(
        self,
        user_id: str,
        context_hash: str,
        prompts: Sequence[Dict[str, Any]],
        *,
        source: str,
        created_at: Optional[str] = None,
        expires_at: str,
    ) -> None:
        created = created_at or _utc_now_iso()
        with self.connect() as conn:
            stmt = dialect_insert(conn, prompt_recommendation_cache).values(
                user_id=user_id,
                context_hash=context_hash,
                prompts_json=json.dumps(list(prompts), ensure_ascii=False),
                source=source,
                created_at=created,
                expires_at=expires_at,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[prompt_recommendation_cache.c.user_id],
                set_={
                    col: getattr(stmt.excluded, col)
                    for col in ("context_hash", "prompts_json", "source", "created_at", "expires_at")
                },
            )
            conn.execute(stmt)
            conn.commit()

    def list_recent_prompt_ids(self, user_id: str, since: str) -> List[str]:
        stmt = (
            select(prompt_impressions.c.prompt_id)
            .where(
                prompt_impressions.c.user_id == user_id,
                prompt_impressions.c.shown_at >= since,
            )
            .order_by(prompt_impressions.c.shown_at.desc())
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [str(row["prompt_id"]) for row in rows]

    def record_prompt_impressions(
        self,
        user_id: str,
        prompt_ids: Sequence[str],
        *,
        shown_at: Optional[str] = None,
    ) -> None:
        shown = shown_at or _utc_now_iso()
        clean_ids = list(
            dict.fromkeys(
                str(value or "").strip()
                for value in prompt_ids
                if str(value or "").strip()
            )
        )
        if not clean_ids:
            return
        with self.connect() as conn:
            stmt = _impression_upsert_stmt(conn)
            conn.executemany(
                stmt,
                [
                    {"user_id": user_id, "prompt_id": prompt_id, "shown_at": shown}
                    for prompt_id in clean_ids
                ],
            )
            conn.commit()

    def take_prompt_recommendation_batch(
        self,
        user_id: str,
        candidates: Sequence[Dict[str, Any]],
        *,
        since: str,
        recent_user_messages: Sequence[str] = (),
    ) -> List[Dict[str, Any]]:
        """Select and record each exposure atomically, including cache hits."""
        recent_stmt = (
            select(prompt_impressions.c.prompt_id)
            .where(
                prompt_impressions.c.user_id == user_id,
                prompt_impressions.c.shown_at >= since,
            )
            .order_by(
                prompt_impressions.c.shown_at.desc(),
                prompt_impressions.c.prompt_id.desc(),
            )
        )
        with self.connect() as conn:
            acquire_write_lock(conn, f"recommendations:{user_id}")
            recent = conn.execute(recent_stmt).fetchall()
            prompts = self.select_batch(
                candidates,
                recently_shown_ids=[str(row["prompt_id"]) for row in recent],
                recent_user_messages=recent_user_messages,
            )
            shown_at = _utc_now_iso()
            stmt = _impression_upsert_stmt(conn)
            conn.executemany(
                stmt,
                [
                    {"user_id": user_id, "prompt_id": row["id"], "shown_at": shown_at}
                    for row in prompts
                ],
            )
            conn.commit()
        return prompts
