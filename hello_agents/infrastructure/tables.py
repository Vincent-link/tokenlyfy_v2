"""Canonical SQLAlchemy Core table definitions matching Alembic migrations."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects import postgresql as postgresql_dialect

metadata = MetaData()

INT64 = BigInteger().with_variant(Integer, "sqlite")
REAL_FLOAT = Float().with_variant(postgresql_dialect.REAL, "postgresql")

user_profiles = Table(
    "user_profiles",
    metadata,
    Column("user_id", Text, primary_key=True),
    Column("coins", Text, nullable=False, server_default=text("'[]'")),
    Column("timeframe", Text, nullable=False, server_default=text("''")),
    Column("risk_preference", Text, nullable=False, server_default=text("''")),
    Column("notes", Text, nullable=False, server_default=text("''")),
    Column("wallet_connections", Text, nullable=False, server_default=text("'[]'")),
    Column(
        "wallet_balance_snapshot", Text, nullable=False, server_default=text("'{}'")
    ),
    Column(
        "wallet_positions_snapshot", Text, nullable=False, server_default=text("'{}'")
    ),
    Column("wallet_tokens_snapshot", Text, nullable=False, server_default=text("'{}'")),
    Column("wallet_synced_at", Text, nullable=False, server_default=text("''")),
)

chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("session_id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("title", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Index("idx_chat_sessions_user", "user_id"),
)

chat_messages = Table(
    "chat_messages",
    metadata,
    Column("id", INT64, primary_key=True, autoincrement=True),
    Column(
        "session_id", Text, ForeignKey("chat_sessions.session_id"), nullable=False
    ),
    Column("role", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("meta", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Index("idx_chat_messages_session", "session_id"),
    Index("idx_chat_messages_session_id", "session_id", "id"),
    sqlite_autoincrement=True,
)

session_summaries = Table(
    "session_summaries",
    metadata,
    Column(
        "session_id", Text, ForeignKey("chat_sessions.session_id"), primary_key=True
    ),
    Column("summary", Text, nullable=False),
    Column("state_json", Text, nullable=False, server_default=text("'{}'")),
    Column(
        "summarized_through_message_id",
        INT64,
        nullable=False,
        server_default=text("0"),
    ),
    Column("token_count", Integer, nullable=False, server_default=text("0")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("updated_at", Text, nullable=False),
)

user_memories = Table(
    "user_memories",
    metadata,
    Column("id", Text, primary_key=True),
    Column("owner_id", Text, nullable=False),
    Column("namespace", Text, nullable=False),
    Column("memory_type", Text, nullable=False),
    Column("memory_key", Text, nullable=True),
    Column("content", Text, nullable=False),
    Column("structured_value", Text, nullable=False, server_default=text("'{}'")),
    Column("asset_symbol", Text, nullable=True),
    Column("asset_mint", Text, nullable=True),
    Column("source_session_id", Text, nullable=True),
    Column("source_message_id", INT64, nullable=True),
    Column("confidence", REAL_FLOAT, nullable=False, server_default=text("1.0")),
    Column("importance", REAL_FLOAT, nullable=False, server_default=text("0.5")),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("expires_at", Text, nullable=True),
    Column("last_used_at", Text, nullable=True),
    Index(
        "idx_user_memories_owner",
        "owner_id",
        "namespace",
        "status",
        "updated_at",
    ),
    Index(
        "idx_user_memories_asset",
        "owner_id",
        "asset_symbol",
        "asset_mint",
        "status",
    ),
)

memory_events = Table(
    "memory_events",
    metadata,
    Column("id", Text, primary_key=True),
    Column("owner_id", Text, nullable=False),
    Column("namespace", Text, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("event_key", Text, nullable=True),
    Column("payload", Text, nullable=False),
    Column("session_id", Text, nullable=True),
    Column("transaction_signature", Text, nullable=True),
    Column("occurred_at", Text, nullable=False),
    Column("expires_at", Text, nullable=True),
    UniqueConstraint("owner_id", "namespace", "event_key"),
    Index("idx_memory_events_owner", "owner_id", "namespace", "occurred_at"),
)

trade_attributions = Table(
    "trade_attributions",
    metadata,
    Column("chain", Text, nullable=False),
    Column("signature", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("session_id", Text, nullable=True),
    Column("request_id", Text, nullable=True),
    Column("input_mint", Text, nullable=True),
    Column("output_mint", Text, nullable=True),
    Column("input_symbol", Text, nullable=True),
    Column("output_symbol", Text, nullable=True),
    Column("input_amount", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    PrimaryKeyConstraint("chain", "signature"),
    Index("idx_trade_attributions_user", "user_id", "wallet_address", "created_at"),
)

wallet_activity_ledger = Table(
    "wallet_activity_ledger",
    metadata,
    Column("chain", Text, nullable=False, server_default=text("'solana'")),
    Column("signature", Text, nullable=False),
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("block_time", INT64, nullable=True),
    Column("activity_json", Text, nullable=False),
    Column(
        "enrichment_status", Text, nullable=False, server_default=text("'signature_only'")
    ),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    PrimaryKeyConstraint("chain", "signature", "wallet_address"),
)
Index(
    "idx_wallet_activity_owner_time",
    wallet_activity_ledger.c.user_id,
    wallet_activity_ledger.c.wallet_address,
    wallet_activity_ledger.c.block_time.desc(),
)

wallet_activity_sync = Table(
    "wallet_activity_sync",
    metadata,
    Column("chain", Text, nullable=False, server_default=text("'solana'")),
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("newest_signature", Text, nullable=True),
    Column("oldest_signature", Text, nullable=True),
    Column("oldest_block_time", INT64, nullable=True),
    Column("history_complete", Integer, nullable=False, server_default=text("0")),
    Column("synced_count", Integer, nullable=False, server_default=text("0")),
    Column("last_error", Text, nullable=True),
    Column("updated_at", Text, nullable=False),
    PrimaryKeyConstraint("chain", "user_id", "wallet_address"),
)

historical_sol_prices = Table(
    "historical_sol_prices",
    metadata,
    Column("requested_at", INT64, primary_key=True, autoincrement=False),
    Column("evidence_json", Text, nullable=True),
    Column("checked_at", INT64, nullable=False),
)

wallet_cost_basis = Table(
    "wallet_cost_basis",
    metadata,
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("signature", Text, nullable=False),
    Column("mint", Text, nullable=False),
    Column("cost_usd", Text, nullable=False),
    Column("note", Text, nullable=False, server_default=text("''")),
    Column("updated_at", Text, nullable=False),
    PrimaryKeyConstraint("user_id", "wallet_address", "signature", "mint"),
)

portfolio_cost_checkpoints = Table(
    "portfolio_cost_checkpoints",
    metadata,
    Column("chain", Text, nullable=False, server_default=text("'solana'")),
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("schema_version", Integer, nullable=False, server_default=text("1")),
    Column("activity_count", Integer, nullable=False, server_default=text("0")),
    Column("fingerprint", Text, nullable=False),
    Column("state_json", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    PrimaryKeyConstraint("chain", "user_id", "wallet_address"),
)

prompt_recommendation_cache = Table(
    "prompt_recommendation_cache",
    metadata,
    Column("user_id", Text, primary_key=True),
    Column("context_hash", Text, nullable=False),
    Column("prompts_json", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
)

prompt_impressions = Table(
    "prompt_impressions",
    metadata,
    Column("user_id", Text, nullable=False),
    Column("prompt_id", Text, nullable=False),
    Column("shown_at", Text, nullable=False),
    Column("show_count", Integer, nullable=False, server_default=text("1")),
    PrimaryKeyConstraint("user_id", "prompt_id"),
    Index("idx_prompt_impressions_user_time", "user_id", "shown_at"),
)

app_meta = Table(
    "app_meta",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
)

price_alerts = Table(
    "price_alerts",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("chain", Text, nullable=False, server_default=text("'solana'")),
    Column("mint", Text, nullable=False),
    Column("symbol", Text, nullable=False),
    Column("direction", Text, nullable=False),
    Column("threshold_usd", REAL_FLOAT, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("one_shot", Integer, nullable=False, server_default=text("1")),
    Column("last_price_usd", REAL_FLOAT, nullable=True),
    Column("consecutive_hits", Integer, nullable=False, server_default=text("0")),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("expires_at", Text, nullable=True),
    Column("triggered_at", Text, nullable=True),
    Index("idx_price_alerts_active", "status", "chain", "mint"),
    Index("idx_price_alerts_status_expires", "status", "expires_at"),
    Index("idx_price_alerts_user", "user_id", "created_at"),
)

alert_notifications = Table(
    "alert_notifications",
    metadata,
    Column("id", Text, primary_key=True),
    Column("alert_id", Text, ForeignKey("price_alerts.id"), nullable=False),
    Column("user_id", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("payload", Text, nullable=False, server_default=text("'{}'")),
    Column("created_at", Text, nullable=False),
    Column("read_at", Text, nullable=True),
    Index("idx_alert_notifications_user", "user_id", "read_at", "created_at"),
)

push_subscriptions = Table(
    "push_subscriptions",
    metadata,
    Column("endpoint", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("p256dh", Text, nullable=False),
    Column("auth", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Index("idx_push_subscriptions_user", "user_id"),
)

wallet_auth_nonces = Table(
    "wallet_auth_nonces",
    metadata,
    Column("address", Text, primary_key=True),
    Column("nonce", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
)

wallet_auth_sessions = Table(
    "wallet_auth_sessions",
    metadata,
    Column("token", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("address", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("last_seen_at", Text, nullable=True),
    Column("expires_at", Text, nullable=False),
    Index("idx_wallet_auth_sessions_user", "user_id"),
)

wallet_auth_challenges = Table(
    "wallet_auth_challenges",
    metadata,
    Column("challenge_id", Text, primary_key=True),
    Column("address", Text, nullable=False),
    Column("nonce", Text, nullable=False),
    Column("message", Text, nullable=False),
    Column("sign_in_input", Text, nullable=False),
    Column("origin", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Index("idx_wallet_auth_challenges_address", "address", "created_at"),
)

solana_trade_intents = Table(
    "solana_trade_intents",
    metadata,
    Column("request_id", Text, primary_key=True),
    Column("user_id", Text, nullable=False),
    Column("wallet_address", Text, nullable=False),
    Column("input_mint", Text, nullable=False),
    Column("output_mint", Text, nullable=False),
    Column("amount", Text, nullable=False),
    Column("input_symbol", Text, nullable=True),
    Column("output_symbol", Text, nullable=True),
    Column("input_decimals", Integer, nullable=True),
    Column("output_decimals", Integer, nullable=True),
    Column("state", Text, nullable=False),
    Column("order_json", Text, nullable=False),
    Column("execute_json", Text, nullable=True),
    Column("signature", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("error_code", Text, nullable=True),
    Column("error_message", Text, nullable=True),
    Column("submitted_at", Text, nullable=True),
    Column("confirmed_at", Text, nullable=True),
    Column("last_checked_at", Text, nullable=True),
    Column("attempt_count", Integer, nullable=False, server_default=text("0")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("prepared_message_hash", Text, nullable=True),
    Column("signed_message_hash", Text, nullable=True),
    Column("wallet_signature", Text, nullable=True),
    Column("signed_transaction", Text, nullable=True),
    Column("provider_status", Text, nullable=True),
    Column("chain_status", Text, nullable=True),
    Column("submission_started_at", Text, nullable=True),
    Column("validation_json", Text, nullable=True),
    Index("idx_solana_trade_user", "user_id", "created_at"),
    Index("idx_solana_trade_signature", "signature"),
    Index("idx_solana_trade_state_expires", "state", "expires_at"),
)

solana_trade_wallet_halts = Table(
    "solana_trade_wallet_halts",
    metadata,
    Column("wallet_address", Text, primary_key=True),
    Column("request_id", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)

PRODUCT_TABLES = (
    user_profiles,
    chat_sessions,
    chat_messages,
    session_summaries,
    user_memories,
    memory_events,
    trade_attributions,
    wallet_activity_ledger,
    wallet_activity_sync,
    historical_sol_prices,
    wallet_cost_basis,
    portfolio_cost_checkpoints,
    prompt_recommendation_cache,
    prompt_impressions,
    app_meta,
    price_alerts,
    alert_notifications,
    push_subscriptions,
)

AUTH_TABLES = (
    wallet_auth_nonces,
    wallet_auth_sessions,
    wallet_auth_challenges,
)

SOLANA_TRADE_TABLES = (
    solana_trade_intents,
    solana_trade_wallet_halts,
)
