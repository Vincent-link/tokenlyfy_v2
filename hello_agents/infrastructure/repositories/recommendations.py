"""Recommendations persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional, Sequence
from hello_agents.infrastructure.database import Repository, acquire_write_lock
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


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
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM prompt_recommendation_cache
                WHERE user_id = ? AND context_hash = ? AND expires_at > ?
                """,
                (user_id, context_hash, current),
            ).fetchone()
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
            conn.execute(
                """
                INSERT INTO prompt_recommendation_cache (
                    user_id, context_hash, prompts_json, source, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    context_hash = excluded.context_hash,
                    prompts_json = excluded.prompts_json,
                    source = excluded.source,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (
                    user_id,
                    context_hash,
                    json.dumps(list(prompts), ensure_ascii=False),
                    source,
                    created,
                    expires_at,
                ),
            )
            conn.commit()

    def list_recent_prompt_ids(self, user_id: str, since: str) -> List[str]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT prompt_id FROM prompt_impressions
                WHERE user_id = ? AND shown_at >= ?
                ORDER BY shown_at DESC
                """,
                (user_id, since),
            ).fetchall()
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
            for prompt_id in clean_ids:
                conn.execute(
                    """
                    INSERT INTO prompt_impressions (user_id, prompt_id, shown_at, show_count)
                    VALUES (?, ?, ?, 1)
                    ON CONFLICT(user_id, prompt_id) DO UPDATE SET
                        shown_at = excluded.shown_at,
                        show_count = prompt_impressions.show_count + 1
                    """,
                    (user_id, prompt_id, shown),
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

        with self.connect() as conn:
            acquire_write_lock(conn, f"recommendations:{user_id}")
            recent = conn.execute(
                "SELECT prompt_id FROM prompt_impressions "
                "WHERE user_id = ? AND shown_at >= ? ORDER BY shown_at DESC, prompt_id DESC",
                (user_id, since),
            ).fetchall()
            prompts = self.select_batch(
                candidates,
                recently_shown_ids=[str(row["prompt_id"]) for row in recent],
                recent_user_messages=recent_user_messages,
            )
            shown_at = _utc_now_iso()
            conn.executemany(
                "INSERT INTO prompt_impressions (user_id, prompt_id, shown_at, show_count) "
                "VALUES (?, ?, ?, 1) ON CONFLICT(user_id, prompt_id) DO UPDATE SET "
                "shown_at = excluded.shown_at, show_count = prompt_impressions.show_count + 1",
                [(user_id, row["id"], shown_at) for row in prompts],
            )
            conn.commit()
        return prompts
