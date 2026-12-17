"""Add hot-path message pagination index and portfolio cost checkpoints table.

Revision ID: 0003_hot_path_indexes_and_checkpoints
Revises: 0002_indexes_and_search
Create Date: 2026-12-17 02:20:00
"""
from __future__ import annotations

from alembic import op

revision = "0003_hot_path_indexes_and_checkpoints"
down_revision = "0002_indexes_and_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id "
        "ON chat_messages(session_id, id)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolio_cost_checkpoints (
            chain TEXT NOT NULL DEFAULT 'solana',
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            schema_version INTEGER NOT NULL DEFAULT 1,
            activity_count INTEGER NOT NULL DEFAULT 0,
            fingerprint TEXT NOT NULL,
            state_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (chain, user_id, wallet_address)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS portfolio_cost_checkpoints")
    op.execute("DROP INDEX IF EXISTS idx_chat_messages_session_id")
