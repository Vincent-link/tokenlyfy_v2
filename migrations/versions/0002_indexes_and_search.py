"""Add expiry composite indexes and PostgreSQL tsvector GIN / SQLite FTS5 v2 index.

Revision ID: 0002_indexes_and_search
Revises: 0001_initial_schema
Create Date: 2026-12-12 23:12:00
"""
from __future__ import annotations

from alembic import op

revision = "0002_indexes_and_search"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_price_alerts_status_expires "
        "ON price_alerts(status, expires_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_solana_trade_state_expires "
        "ON solana_trade_intents(state, expires_at)"
    )
    if dialect == "postgresql":
        op.execute(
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
        op.execute(
            "INSERT INTO app_meta (key, value) VALUES ('memory_search_backend', 'pg_tsvector') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
    else:
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_insert")
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_update")
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_delete")
        op.execute("DROP TABLE IF EXISTS user_memories_fts")
        op.execute(
            """
            CREATE VIRTUAL TABLE user_memories_fts USING fts5(
                content,
                memory_key,
                asset_symbol,
                asset_mint,
                content = 'user_memories',
                content_rowid = 'rowid',
                tokenize = 'unicode61'
            )
            """
        )
        op.execute(
            """
            CREATE TRIGGER user_memories_fts_insert
            AFTER INSERT ON user_memories BEGIN
                INSERT INTO user_memories_fts (
                    rowid, content, memory_key, asset_symbol, asset_mint
                ) VALUES (
                    new.rowid, new.content, new.memory_key,
                    new.asset_symbol, new.asset_mint
                );
            END
            """
        )
        op.execute(
            """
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
            END
            """
        )
        op.execute(
            """
            CREATE TRIGGER user_memories_fts_delete
            AFTER DELETE ON user_memories BEGIN
                INSERT INTO user_memories_fts (
                    user_memories_fts, rowid, content, memory_key,
                    asset_symbol, asset_mint
                ) VALUES (
                    'delete', old.rowid, old.content, old.memory_key,
                    old.asset_symbol, old.asset_mint
                );
            END
            """
        )
        op.execute("INSERT INTO user_memories_fts(user_memories_fts) VALUES('rebuild')")
        op.execute(
            "INSERT INTO app_meta (key, value) VALUES ('memory_fts5', '2') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    op.execute("DROP INDEX IF EXISTS idx_price_alerts_status_expires")
    op.execute("DROP INDEX IF EXISTS idx_solana_trade_state_expires")
    if dialect == "postgresql":
        op.execute("DROP INDEX IF EXISTS idx_user_memories_tsvector")
    else:
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_insert")
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_update")
        op.execute("DROP TRIGGER IF EXISTS user_memories_fts_delete")
        op.execute("DROP TABLE IF EXISTS user_memories_fts")
