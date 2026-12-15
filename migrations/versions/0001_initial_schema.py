"""Initial Noa product, auth, and Solana trade intent tables.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-12 23:10:00
"""
from __future__ import annotations

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def _id_pk_type(dialect_name: str) -> str:
    return "BIGSERIAL PRIMARY KEY" if dialect_name == "postgresql" else "INTEGER PRIMARY KEY AUTOINCREMENT"


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    msg_id_col = _id_pk_type(dialect)
    int64_col = "BIGINT" if dialect == "postgresql" else "INTEGER"

    statements = [
        """
        CREATE TABLE IF NOT EXISTS user_profiles (
            user_id TEXT PRIMARY KEY,
            coins TEXT NOT NULL DEFAULT '[]',
            timeframe TEXT NOT NULL DEFAULT '',
            risk_preference TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            wallet_connections TEXT NOT NULL DEFAULT '[]',
            wallet_balance_snapshot TEXT NOT NULL DEFAULT '{}',
            wallet_positions_snapshot TEXT NOT NULL DEFAULT '{}',
            wallet_tokens_snapshot TEXT NOT NULL DEFAULT '{}',
            wallet_synced_at TEXT NOT NULL DEFAULT ''
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS chat_sessions (
            session_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_chat_sessions_user ON chat_sessions(user_id)",
        f"""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id {msg_id_col},
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            meta TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id)",
        f"""
        CREATE TABLE IF NOT EXISTS session_summaries (
            session_id TEXT PRIMARY KEY,
            summary TEXT NOT NULL,
            state_json TEXT NOT NULL DEFAULT '{{}}',
            summarized_through_message_id {int64_col} NOT NULL DEFAULT 0,
            token_count INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS user_memories (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            namespace TEXT NOT NULL,
            memory_type TEXT NOT NULL,
            memory_key TEXT,
            content TEXT NOT NULL,
            structured_value TEXT NOT NULL DEFAULT '{{}}',
            asset_symbol TEXT,
            asset_mint TEXT,
            source_session_id TEXT,
            source_message_id {int64_col},
            confidence REAL NOT NULL DEFAULT 1.0,
            importance REAL NOT NULL DEFAULT 0.5,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT,
            last_used_at TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_user_memories_owner ON user_memories(owner_id, namespace, status, updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_user_memories_asset ON user_memories(owner_id, asset_symbol, asset_mint, status)",
        """
        CREATE TABLE IF NOT EXISTS memory_events (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            namespace TEXT NOT NULL,
            event_type TEXT NOT NULL,
            event_key TEXT,
            payload TEXT NOT NULL,
            session_id TEXT,
            transaction_signature TEXT,
            occurred_at TEXT NOT NULL,
            expires_at TEXT,
            UNIQUE(owner_id, namespace, event_key)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_memory_events_owner ON memory_events(owner_id, namespace, occurred_at)",
        """
        CREATE TABLE IF NOT EXISTS trade_attributions (
            chain TEXT NOT NULL,
            signature TEXT NOT NULL,
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            source TEXT NOT NULL,
            session_id TEXT,
            request_id TEXT,
            input_mint TEXT,
            output_mint TEXT,
            input_symbol TEXT,
            output_symbol TEXT,
            input_amount TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(chain, signature)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_trade_attributions_user ON trade_attributions(user_id, wallet_address, created_at)",
        f"""
        CREATE TABLE IF NOT EXISTS wallet_activity_ledger (
            chain TEXT NOT NULL DEFAULT 'solana',
            signature TEXT NOT NULL,
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            block_time {int64_col},
            activity_json TEXT NOT NULL,
            enrichment_status TEXT NOT NULL DEFAULT 'signature_only',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(chain, signature, wallet_address)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_wallet_activity_owner_time ON wallet_activity_ledger(user_id, wallet_address, block_time DESC)",
        f"""
        CREATE TABLE IF NOT EXISTS wallet_activity_sync (
            chain TEXT NOT NULL DEFAULT 'solana',
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            newest_signature TEXT,
            oldest_signature TEXT,
            oldest_block_time {int64_col},
            history_complete INTEGER NOT NULL DEFAULT 0,
            synced_count INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(chain, user_id, wallet_address)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS historical_sol_prices (
            requested_at {int64_col} PRIMARY KEY,
            evidence_json TEXT,
            checked_at {int64_col} NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS wallet_cost_basis (
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            signature TEXT NOT NULL,
            mint TEXT NOT NULL,
            cost_usd TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(user_id, wallet_address, signature, mint)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS prompt_recommendation_cache (
            user_id TEXT PRIMARY KEY,
            context_hash TEXT NOT NULL,
            prompts_json TEXT NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS prompt_impressions (
            user_id TEXT NOT NULL,
            prompt_id TEXT NOT NULL,
            shown_at TEXT NOT NULL,
            show_count INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(user_id, prompt_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_prompt_impressions_user_time ON prompt_impressions(user_id, shown_at)",
        "CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
        """
        CREATE TABLE IF NOT EXISTS price_alerts (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            chain TEXT NOT NULL DEFAULT 'solana',
            mint TEXT NOT NULL,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            threshold_usd REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            one_shot INTEGER NOT NULL DEFAULT 1,
            last_price_usd REAL,
            consecutive_hits INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            expires_at TEXT,
            triggered_at TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_price_alerts_active ON price_alerts(status, chain, mint)",
        "CREATE INDEX IF NOT EXISTS idx_price_alerts_user ON price_alerts(user_id, created_at)",
        """
        CREATE TABLE IF NOT EXISTS alert_notifications (
            id TEXT PRIMARY KEY,
            alert_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            read_at TEXT,
            FOREIGN KEY(alert_id) REFERENCES price_alerts(id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_alert_notifications_user ON alert_notifications(user_id, read_at, created_at)",
        """
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            endpoint TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_push_subscriptions_user ON push_subscriptions(user_id)",
        """
        CREATE TABLE IF NOT EXISTS wallet_auth_nonces (
            address TEXT PRIMARY KEY,
            nonce TEXT NOT NULL,
            message TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS wallet_auth_sessions (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            address TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_seen_at TEXT,
            expires_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_wallet_auth_sessions_user ON wallet_auth_sessions(user_id)",
        """
        CREATE TABLE IF NOT EXISTS wallet_auth_challenges (
            challenge_id TEXT PRIMARY KEY,
            address TEXT NOT NULL,
            nonce TEXT NOT NULL,
            message TEXT NOT NULL,
            sign_in_input TEXT NOT NULL,
            origin TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_wallet_auth_challenges_address ON wallet_auth_challenges(address, created_at)",
        """
        CREATE TABLE IF NOT EXISTS solana_trade_intents (
            request_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            wallet_address TEXT NOT NULL,
            input_mint TEXT NOT NULL,
            output_mint TEXT NOT NULL,
            amount TEXT NOT NULL,
            input_symbol TEXT,
            output_symbol TEXT,
            input_decimals INTEGER,
            output_decimals INTEGER,
            state TEXT NOT NULL,
            order_json TEXT NOT NULL,
            execute_json TEXT,
            signature TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            error_code TEXT,
            error_message TEXT,
            submitted_at TEXT,
            confirmed_at TEXT,
            last_checked_at TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1,
            prepared_message_hash TEXT,
            signed_message_hash TEXT,
            wallet_signature TEXT,
            signed_transaction TEXT,
            provider_status TEXT,
            chain_status TEXT,
            submission_started_at TEXT,
            validation_json TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_solana_trade_user ON solana_trade_intents(user_id, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_solana_trade_signature ON solana_trade_intents(signature)",
        """
        CREATE TABLE IF NOT EXISTS solana_trade_wallet_halts (
            wallet_address TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
    ]
    for stmt in statements:
        op.execute(stmt)


def downgrade() -> None:
    tables = [
        "solana_trade_wallet_halts",
        "solana_trade_intents",
        "wallet_auth_challenges",
        "wallet_auth_sessions",
        "wallet_auth_nonces",
        "push_subscriptions",
        "alert_notifications",
        "price_alerts",
        "app_meta",
        "prompt_impressions",
        "prompt_recommendation_cache",
        "wallet_cost_basis",
        "historical_sol_prices",
        "wallet_activity_sync",
        "wallet_activity_ledger",
        "trade_attributions",
        "memory_events",
        "user_memories",
        "session_summaries",
        "chat_messages",
        "chat_sessions",
        "user_profiles",
    ]
    for table in tables:
        op.execute(f"DROP TABLE IF EXISTS {table}")
