"""Idempotent product schema initialization backed by canonical SQLAlchemy Core tables."""

from __future__ import annotations

import logging
import os
import sqlite3
from sqlalchemy import select
from hello_agents.infrastructure.database import (
    acquire_write_lock,
    dialect_insert,
    ensure_tables,
    is_postgres_conn,
    table_columns,
)
from hello_agents.infrastructure.tables import PRODUCT_TABLES, app_meta
from hello_agents.utils.sqlite_security import secure_sqlite_artifacts

logger = logging.getLogger(__name__)


def _skip_runtime_schema_init(is_postgres: bool) -> bool:
    return is_postgres and os.getenv("SKIP_RUNTIME_SCHEMA_INIT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _upsert_app_meta(conn, key: str, value: str) -> None:
    stmt = (
        dialect_insert(conn, app_meta)
        .values(key=key, value=value)
        .on_conflict_do_update(
            index_elements=[app_meta.c.key],
            set_={"value": value},
        )
    )
    conn.execute(stmt)


def initialize_product_schema(database) -> None:
    is_postgres = getattr(database, "dialect", "sqlite") == "postgresql"
    if _skip_runtime_schema_init(is_postgres):
        return
    with database.connect() as conn:
        if is_postgres_conn(conn):
            acquire_write_lock(conn, "schema:init")
        else:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")

        ensure_tables(conn, PRODUCT_TABLES)

        profile_cols = table_columns(conn, "user_profiles")
        if "wallet_positions_snapshot" not in profile_cols:
            conn.execute(
                "ALTER TABLE user_profiles ADD COLUMN wallet_positions_snapshot TEXT NOT NULL DEFAULT '{}'"
            )
        if "wallet_tokens_snapshot" not in profile_cols:
            conn.execute(
                "ALTER TABLE user_profiles ADD COLUMN wallet_tokens_snapshot TEXT NOT NULL DEFAULT '{}'"
            )
        msg_cols = table_columns(conn, "chat_messages")
        if "meta" not in msg_cols:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN meta TEXT")

        if is_postgres_conn(conn):
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_user_memories_tsvector
                ON user_memories
                USING GIN (
                    to_tsvector(
                        'simple',
                        coalesce(content, '') || ' ' ||
                        coalesce(memory_key, '') || ' ' ||
                        coalesce(asset_symbol, '') || ' ' ||
                        coalesce(asset_mint, '')
                    )
                )
                """
            )
            _upsert_app_meta(conn, "memory_search_backend", "pg_tsvector")
            conn.commit()
            return

        try:
            fts_version_row = conn.execute(
                select(app_meta.c.value).where(app_meta.c.key == "memory_fts5")
            ).fetchone()
            fts_version = str(fts_version_row["value"]) if fts_version_row else ""
            if fts_version != "2":
                # Migrate legacy standalone FTS5 (which used UNINDEXED id scans)
                # to an external-content FTS5 index keyed by O(1) SQLite rowid.
                conn.executescript(
                    """
                    DROP TRIGGER IF EXISTS user_memories_fts_insert;
                    DROP TRIGGER IF EXISTS user_memories_fts_update;
                    DROP TRIGGER IF EXISTS user_memories_fts_delete;
                    DROP TABLE IF EXISTS user_memories_fts;
                    CREATE VIRTUAL TABLE user_memories_fts USING fts5(
                        content,
                        memory_key,
                        asset_symbol,
                        asset_mint,
                        content = 'user_memories',
                        content_rowid = 'rowid',
                        tokenize = 'unicode61'
                    );
                    CREATE TRIGGER user_memories_fts_insert
                    AFTER INSERT ON user_memories BEGIN
                        INSERT INTO user_memories_fts (
                            rowid, content, memory_key, asset_symbol, asset_mint
                        ) VALUES (
                            new.rowid, new.content, new.memory_key,
                            new.asset_symbol, new.asset_mint
                        );
                    END;
                    CREATE TRIGGER user_memories_fts_update
                    AFTER UPDATE ON user_memories BEGIN
                        INSERT INTO user_memories_fts (
                            user_memories_fts, rowid, content, memory_key,
                            asset_symbol, asset_mint
                        ) VALUES (
                            'delete', old.rowid, old.content, old.memory_key,
                            old.asset_symbol, old.asset_mint
                        );
                        INSERT INTO user_memories_fts (
                            rowid, content, memory_key, asset_symbol, asset_mint
                        ) VALUES (
                            new.rowid, new.content, new.memory_key,
                            new.asset_symbol, new.asset_mint
                        );
                    END;
                    CREATE TRIGGER user_memories_fts_delete
                    AFTER DELETE ON user_memories BEGIN
                        INSERT INTO user_memories_fts (
                            user_memories_fts, rowid, content, memory_key,
                            asset_symbol, asset_mint
                        ) VALUES (
                            'delete', old.rowid, old.content, old.memory_key,
                            old.asset_symbol, old.asset_mint
                        );
                    END;
                    INSERT INTO user_memories_fts(user_memories_fts) VALUES('rebuild');
                    """
                )
                _upsert_app_meta(conn, "memory_fts5", "2")
        except sqlite3.OperationalError as exc:
            logger.info(
                "sqlite_fts5_unavailable fallback=deterministic exception_type=%s",
                type(exc).__name__,
            )
        conn.commit()
    secure_sqlite_artifacts(database.db_path)
