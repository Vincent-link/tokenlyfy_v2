"""Metadata persistence."""

from __future__ import annotations
import logging
from typing import Optional
from sqlalchemy import select
from hello_agents.infrastructure.database import Repository, dialect_insert
from hello_agents.infrastructure.tables import app_meta

logger = logging.getLogger(__name__)


class MetadataRepository(Repository):
    def get_app_meta(self, key: str) -> Optional[str]:
        stmt = select(app_meta.c.value).where(app_meta.c.key == key)
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        return str(row["value"]) if row else None

    def set_app_meta(self, key: str, value: str) -> None:
        with self.connect() as conn:
            stmt = dialect_insert(conn, app_meta).values(key=key, value=value)
            stmt = stmt.on_conflict_do_update(
                index_elements=[app_meta.c.key],
                set_={"value": stmt.excluded.value},
            )
            conn.execute(stmt)
            conn.commit()
