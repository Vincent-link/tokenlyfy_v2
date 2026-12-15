"""Idempotent product schema initialization; existing table/column names are retained."""

import logging
import os
import sqlite3
from hello_agents.infrastructure.database import acquire_write_lock
from hello_agents.utils.sqlite_security import secure_sqlite_artifacts

logger = logging.getLogger(__name__)


def _skip_runtime_schema_init(is_postgres: bool) -> bool:
    return is_postgres and os.getenv("SKIP_RUNTIME_SCHEMA_INIT", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def initialize_product_schema(database) -> None:
    is_postgres = getattr(database, "dialect", "sqlite") == "postgresql"
    if _skip_runtime_schema_init(is_postgres):
        return
    int64_type = "BIGINT" if is_postgres else "INTEGER"
    with database.connect() as conn:
        if is_postgres:
            acquire_write_lock(conn, "schema:init")
        else:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id TEXT PRIMARY KEY,
                coins TEXT NOT NULL DEFAULT '[]',
                timeframe TEXT NOT NULL DEFAULT '',
                risk_preference TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                wallet_connections TEXT NOT NULL DEFAULT '[]',
                wallet_balance_snapshot TEXT NOT NULL DEFAULT '{{}}',
                wallet_synced_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS chat_sessions (
                session_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_chat_sessions_user ON chat_sessions(user_id);
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id)
            );
            CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id);
            CREATE TABLE IF NOT EXISTS session_summaries (
                session_id TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                state_json TEXT NOT NULL DEFAULT '{{}}',
                summarized_through_message_id {int64_type} NOT NULL DEFAULT 0,
                token_count INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(session_id) REFERENCES chat_sessions(session_id)
            );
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
                source_message_id {int64_type},
                confidence REAL NOT NULL DEFAULT 1.0,
                importance REAL NOT NULL DEFAULT 0.5,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                last_used_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_user_memories_owner
                ON user_memories(owner_id, namespace, status, updated_at);
            CREATE INDEX IF NOT EXISTS idx_user_memories_asset
                ON user_memories(owner_id, asset_symbol, asset_mint, status);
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
            );
            CREATE INDEX IF NOT EXISTS idx_memory_events_owner
                ON memory_events(owner_id, namespace, occurred_at);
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
            );
            CREATE INDEX IF NOT EXISTS idx_trade_attributions_user
                ON trade_attributions(user_id, wallet_address, created_at);
            CREATE TABLE IF NOT EXISTS wallet_activity_ledger (
                chain TEXT NOT NULL DEFAULT 'solana',
                signature TEXT NOT NULL,
                user_id TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                block_time {int64_type},
                activity_json TEXT NOT NULL,
                enrichment_status TEXT NOT NULL DEFAULT 'signature_only',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(chain, signature, wallet_address)
            );
            CREATE INDEX IF NOT EXISTS idx_wallet_activity_owner_time
                ON wallet_activity_ledger(user_id, wallet_address, block_time DESC);
            CREATE TABLE IF NOT EXISTS wallet_activity_sync (
                chain TEXT NOT NULL DEFAULT 'solana',
                user_id TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                newest_signature TEXT,
                oldest_signature TEXT,
                oldest_block_time {int64_type},
                history_complete INTEGER NOT NULL DEFAULT 0,
                synced_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(chain, user_id, wallet_address)
            );
            CREATE TABLE IF NOT EXISTS historical_sol_prices (
                requested_at {int64_type} PRIMARY KEY,
                evidence_json TEXT,
                checked_at {int64_type} NOT NULL
            );
            CREATE TABLE IF NOT EXISTS wallet_cost_basis (
                user_id TEXT NOT NULL,
                wallet_address TEXT NOT NULL,
                signature TEXT NOT NULL,
                mint TEXT NOT NULL,
                cost_usd TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY(user_id, wallet_address, signature, mint)
            );
            CREATE TABLE IF NOT EXISTS prompt_recommendation_cache (
                user_id TEXT PRIMARY KEY,
                context_hash TEXT NOT NULL,
                prompts_json TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS prompt_impressions (
                user_id TEXT NOT NULL,
                prompt_id TEXT NOT NULL,
                shown_at TEXT NOT NULL,
                show_count INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(user_id, prompt_id)
            );
            CREATE INDEX IF NOT EXISTS idx_prompt_impressions_user_time
                ON prompt_impressions(user_id, shown_at);
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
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
            );
            CREATE INDEX IF NOT EXISTS idx_price_alerts_active
                ON price_alerts(status, chain, mint);
            CREATE INDEX IF NOT EXISTS idx_price_alerts_status_expires
                ON price_alerts(status, expires_at);
            CREATE INDEX IF NOT EXISTS idx_price_alerts_user
                ON price_alerts(user_id, created_at);
            CREATE TABLE IF NOT EXISTS alert_notifications (
                id TEXT PRIMARY KEY,
                alert_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{{}}',
                created_at TEXT NOT NULL,
                read_at TEXT,
                FOREIGN KEY(alert_id) REFERENCES price_alerts(id)
            );
            CREATE INDEX IF NOT EXISTS idx_alert_notifications_user
                ON alert_notifications(user_id, read_at, created_at);
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                endpoint TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                p256dh TEXT NOT NULL,
                auth TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_push_subscriptions_user
                ON push_subscriptions(user_id);
            """
        )
        if is_postgres:
            profile_cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(user_profiles)").fetchall()
            }
            if "wallet_positions_snapshot" not in profile_cols:
                conn.execute(
                    "ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS wallet_positions_snapshot TEXT NOT NULL DEFAULT '{}'"
                )
            if "wallet_tokens_snapshot" not in profile_cols:
                conn.execute(
                    "ALTER TABLE user_profiles ADD COLUMN IF NOT EXISTS wallet_tokens_snapshot TEXT NOT NULL DEFAULT '{}'"
                )
            msg_cols = {
                str(row["name"])
                for row in conn.execute("PRAGMA table_info(chat_messages)").fetchall()
            }
            if "meta" not in msg_cols:
                conn.execute(
                    "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS meta TEXT"
                )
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
            conn.execute(
                "INSERT INTO app_meta (key, value) VALUES ('memory_search_backend', 'pg_tsvector') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )
            conn.commit()
            return

        try:
            conn.execute(
                "ALTER TABLE user_profiles ADD COLUMN wallet_positions_snapshot TEXT NOT NULL DEFAULT '{}'"
            )
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute(
                "ALTER TABLE user_profiles ADD COLUMN wallet_tokens_snapshot TEXT NOT NULL DEFAULT '{}'"
            )
        except sqlite3.OperationalError:
            pass
        try:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN meta TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            fts_version_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'memory_fts5'"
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
                conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('memory_fts5', '2')"
                )
        except sqlite3.OperationalError as exc:
            logger.info(
                "sqlite_fts5_unavailable fallback=deterministic exception_type=%s",
                type(exc).__name__,
            )
        conn.commit()
    secure_sqlite_artifacts(database.db_path)
