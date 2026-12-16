"""Metadata persistence."""

from __future__ import annotations
import logging
from typing import Optional
from hello_agents.infrastructure.database import Repository

logger = logging.getLogger(__name__)


class MetadataRepository(Repository):
    def get_app_meta(self, key: str) -> Optional[str]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_app_meta(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()
