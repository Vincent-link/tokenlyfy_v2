"""交易 API 专用 SQLite：用户画像 + 会话消息；可选从 JSON profile 文件迁移。"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from hello_agents.assistants.user_profile import UserProfile, _profile_dir

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TradingStorage:
    """Profiles, authenticated chat history, summaries, long-term memories and events."""

    def __init__(self, db_path: Optional[str] = None, migrate_json: bool = True):
        base = os.path.join(os.path.dirname(os.path.dirname(__file__)), "..")
        default_db = os.path.abspath(os.path.join(base, "memory_data", "user_profiles.db"))
        self.db_path = os.path.abspath(db_path or os.getenv("USER_PROFILE_DB_PATH", default_db))
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_schema()
        if migrate_json and os.getenv("USER_PROFILE_SKIP_JSON_MIGRATE", "").lower() not in ("1", "true", "yes"):
            self._migrate_json_profiles_once()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id TEXT PRIMARY KEY,
                    coins TEXT NOT NULL DEFAULT '[]',
                    timeframe TEXT NOT NULL DEFAULT '',
                    risk_preference TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    wallet_connections TEXT NOT NULL DEFAULT '[]',
                    wallet_balance_snapshot TEXT NOT NULL DEFAULT '{}',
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
                    state_json TEXT NOT NULL DEFAULT '{}',
                    summarized_through_message_id INTEGER NOT NULL DEFAULT 0,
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
                    structured_value TEXT NOT NULL DEFAULT '{}',
                    asset_symbol TEXT,
                    asset_mint TEXT,
                    source_session_id TEXT,
                    source_message_id INTEGER,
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
                CREATE INDEX IF NOT EXISTS idx_price_alerts_user
                    ON price_alerts(user_id, created_at);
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
                conn.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS user_memories_fts USING fts5(
                        id UNINDEXED,
                        owner_id UNINDEXED,
                        content,
                        memory_key,
                        asset_symbol,
                        asset_mint,
                        tokenize = 'unicode61'
                    );
                    CREATE TRIGGER IF NOT EXISTS user_memories_fts_insert
                    AFTER INSERT ON user_memories BEGIN
                        INSERT INTO user_memories_fts (
                            id, owner_id, content, memory_key, asset_symbol, asset_mint
                        ) VALUES (
                            new.id, new.owner_id, new.content, new.memory_key,
                            new.asset_symbol, new.asset_mint
                        );
                    END;
                    CREATE TRIGGER IF NOT EXISTS user_memories_fts_update
                    AFTER UPDATE ON user_memories BEGIN
                        DELETE FROM user_memories_fts WHERE id = old.id;
                        INSERT INTO user_memories_fts (
                            id, owner_id, content, memory_key, asset_symbol, asset_mint
                        ) VALUES (
                            new.id, new.owner_id, new.content, new.memory_key,
                            new.asset_symbol, new.asset_mint
                        );
                    END;
                    CREATE TRIGGER IF NOT EXISTS user_memories_fts_delete
                    AFTER DELETE ON user_memories BEGIN
                        DELETE FROM user_memories_fts WHERE id = old.id;
                    END;
                    """
                )
                conn.execute(
                    """
                    INSERT INTO user_memories_fts (
                        id, owner_id, content, memory_key, asset_symbol, asset_mint
                    )
                    SELECT m.id, m.owner_id, m.content, m.memory_key, m.asset_symbol, m.asset_mint
                    FROM user_memories m
                    WHERE NOT EXISTS (
                        SELECT 1 FROM user_memories_fts f WHERE f.id = m.id
                    )
                    """
                )
                conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('memory_fts5', '1')"
                )
            except sqlite3.OperationalError as exc:
                logger.info("SQLite FTS5 unavailable; memory recall will use deterministic fallback: %s", exc)
            conn.commit()

    def _migrate_json_profiles_once(self) -> None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = 'json_profiles_migrated'").fetchone()
            if row and row[0] == "1":
                return
        base = _profile_dir()
        if not os.path.isdir(base):
            return
        count = 0
        for name in os.listdir(base):
            if not name.endswith(".json"):
                continue
            path = os.path.join(base, name)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                uid = d.get("user_id") or name[:-5]
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO user_profiles (
                            user_id, coins, timeframe, risk_preference, notes,
                            wallet_connections, wallet_balance_snapshot, wallet_positions_snapshot,
                            wallet_tokens_snapshot, wallet_synced_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            uid,
                            json.dumps(d.get("coins", []), ensure_ascii=False),
                            d.get("timeframe", "") or "",
                            d.get("risk_preference", "") or "",
                            d.get("notes", "") or "",
                            json.dumps(d.get("wallet_connections", []), ensure_ascii=False),
                            json.dumps(d.get("wallet_balance_snapshot", {}), ensure_ascii=False),
                            json.dumps(d.get("wallet_positions_snapshot", {}), ensure_ascii=False),
                            json.dumps(d.get("wallet_tokens_snapshot", {}), ensure_ascii=False),
                            d.get("wallet_synced_at", "") or "",
                        ),
                    )
                    conn.commit()
                count += 1
            except Exception as e:
                logger.warning("迁移 profile 失败 %s: %s", path, e)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('json_profiles_migrated', '1')",
            )
            conn.commit()
        if count:
            logger.info("已从 JSON 迁移 %s 条用户画像到 SQLite: %s", count, self.db_path)

    def get_profile(self, user_id: str) -> Optional[UserProfile]:
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                return None
            rd = dict(row)
            pos_raw = rd.get("wallet_positions_snapshot") or "{}"
            tok_raw = rd.get("wallet_tokens_snapshot") or "{}"
            return UserProfile(
                user_id=row["user_id"],
                coins=json.loads(row["coins"] or "[]"),
                timeframe=row["timeframe"] or "",
                risk_preference=row["risk_preference"] or "",
                notes=row["notes"] or "",
                wallet_connections=json.loads(row["wallet_connections"] or "[]"),
                wallet_balance_snapshot=json.loads(row["wallet_balance_snapshot"] or "{}"),
                wallet_positions_snapshot=json.loads(pos_raw or "{}"),
                wallet_tokens_snapshot=json.loads(tok_raw or "{}"),
                wallet_synced_at=row["wallet_synced_at"] or "",
            )
        except Exception as e:
            logger.debug("读取画像失败 %s: %s", user_id, e)
            return None

    def set_profile(self, profile: UserProfile) -> None:
        d = asdict(profile)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO user_profiles (
                    user_id, coins, timeframe, risk_preference, notes,
                    wallet_connections, wallet_balance_snapshot, wallet_positions_snapshot,
                    wallet_tokens_snapshot, wallet_synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    profile.user_id,
                    json.dumps(d["coins"], ensure_ascii=False),
                    d["timeframe"],
                    d["risk_preference"],
                    d["notes"],
                    json.dumps(d["wallet_connections"], ensure_ascii=False),
                    json.dumps(d["wallet_balance_snapshot"], ensure_ascii=False),
                    json.dumps(d.get("wallet_positions_snapshot", {}), ensure_ascii=False),
                    json.dumps(d.get("wallet_tokens_snapshot", {}), ensure_ascii=False),
                    d["wallet_synced_at"],
                ),
            )
            conn.commit()

    def update_profile(self, user_id: str, **kwargs: Any) -> UserProfile:
        profile = self.get_profile(user_id) or UserProfile(user_id=user_id)
        for k, v in kwargs.items():
            if hasattr(profile, k):
                setattr(profile, k, v)
        self.set_profile(profile)
        return profile

    # --- chat ---
    def get_session_owner(self, session_id: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT user_id FROM chat_sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return row["user_id"] if row else None

    def create_session(self, session_id: str, user_id: str, title: str = "") -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO chat_sessions (session_id, user_id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, user_id, title or "", now, now),
            )
            conn.commit()

    def touch_session(self, session_id: str) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
            conn.commit()

    def list_messages(self, session_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, meta, created_at FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item: Dict[str, Any] = {
                "id": r["id"],
                "role": r["role"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            raw = r["meta"]
            if raw:
                try:
                    item["meta"] = json.loads(raw)
                except Exception:
                    item["meta"] = None
            else:
                item["meta"] = None
            out.append(item)
        return out

    def append_messages(
        self,
        session_id: str,
        pairs: List[Tuple[str, str, Optional[str]]],
    ) -> List[int]:
        """pairs: (role, content, meta_json_or_none)。meta 用于助手气泡 UI（quick_actions、deposit_card、swap_intent、trade_status）。"""
        now = _utc_now_iso()
        inserted: List[int] = []
        with self._connect() as conn:
            for tup in pairs:
                role = tup[0]
                content = tup[1]
                meta = tup[2] if len(tup) > 2 else None
                cursor = conn.execute(
                    "INSERT INTO chat_messages (session_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                    (session_id, role, content, meta, now),
                )
                inserted.append(int(cursor.lastrowid))
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, session_id)
            )
            conn.commit()
        return inserted

    def get_message(self, session_id: str, message_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, session_id, role, content, meta, created_at FROM chat_messages WHERE id = ? AND session_id = ?",
                (int(message_id), session_id),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["meta"] = json.loads(data.get("meta") or "{}")
        except Exception:
            data["meta"] = {}
        return data

    def update_message_meta(
        self,
        session_id: str,
        message_id: int,
        patch: Dict[str, Any],
    ) -> bool:
        message = self.get_message(session_id, message_id)
        if not message or message.get("role") != "assistant":
            return False
        meta = dict(message.get("meta") or {})
        meta.update(patch or {})
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE chat_messages SET meta = ? WHERE id = ? AND session_id = ?",
                (json.dumps(meta, ensure_ascii=False), int(message_id), session_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def list_sessions(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.session_id, s.title, s.created_at, s.updated_at
                FROM chat_sessions AS s
                WHERE s.user_id = ?
                  AND EXISTS (
                      SELECT 1 FROM chat_messages AS m WHERE m.session_id = s.session_id
                  )
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_session_if_empty(self, session_id: str, user_id: str) -> bool:
        """删除失败请求遗留的空壳会话；已有任何消息时绝不删除。"""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                DELETE FROM chat_sessions
                WHERE session_id = ? AND user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM chat_messages WHERE chat_messages.session_id = chat_sessions.session_id
                  )
                """,
                (session_id, user_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def count_messages(self, session_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM chat_messages WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row["c"]) if row else 0

    def list_recent_user_messages(self, user_id: str, limit: int = 40) -> List[str]:
        """推荐去重用：只读取该用户最近发送的文本，不暴露其它会话。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT m.content
                FROM chat_messages m
                JOIN chat_sessions s ON s.session_id = m.session_id
                WHERE s.user_id = ? AND m.role = 'user'
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (user_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [str(row["content"] or "") for row in rows if str(row["content"] or "").strip()]

    def get_prompt_recommendation_cache(
        self,
        user_id: str,
        context_hash: str,
        *,
        now: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        current = now or _utc_now_iso()
        with self._connect() as conn:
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
        with self._connect() as conn:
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
        with self._connect() as conn:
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
            dict.fromkeys(str(value or "").strip() for value in prompt_ids if str(value or "").strip())
        )
        if not clean_ids:
            return
        with self._connect() as conn:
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

    # --- verified onchain trade attribution ---
    def record_trade_attribution(
        self,
        *,
        signature: str,
        user_id: str,
        wallet_address: str,
        source: str = "noa_assisted",
        chain: str = "solana",
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        input_mint: Optional[str] = None,
        output_mint: Optional[str] = None,
        input_symbol: Optional[str] = None,
        output_symbol: Optional[str] = None,
        input_amount: Optional[str] = None,
    ) -> None:
        """Persist provenance only after a transaction signature has been verified."""
        sig = str(signature or "").strip()
        uid = str(user_id or "").strip()
        wallet = str(wallet_address or "").strip()
        if not sig or not uid or not wallet:
            raise ValueError("signature, user_id and wallet_address are required")
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trade_attributions (
                    chain, signature, user_id, wallet_address, source, session_id,
                    request_id, input_mint, output_mint, input_symbol,
                    output_symbol, input_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chain, signature) DO UPDATE SET
                    user_id = excluded.user_id,
                    wallet_address = excluded.wallet_address,
                    source = excluded.source,
                    session_id = COALESCE(excluded.session_id, trade_attributions.session_id),
                    request_id = COALESCE(excluded.request_id, trade_attributions.request_id),
                    input_mint = COALESCE(excluded.input_mint, trade_attributions.input_mint),
                    output_mint = COALESCE(excluded.output_mint, trade_attributions.output_mint),
                    input_symbol = COALESCE(excluded.input_symbol, trade_attributions.input_symbol),
                    output_symbol = COALESCE(excluded.output_symbol, trade_attributions.output_symbol),
                    input_amount = COALESCE(excluded.input_amount, trade_attributions.input_amount),
                    updated_at = excluded.updated_at
                """,
                (
                    chain,
                    sig,
                    uid,
                    wallet,
                    source,
                    session_id,
                    request_id,
                    input_mint,
                    output_mint,
                    input_symbol,
                    output_symbol,
                    input_amount,
                    now,
                    now,
                ),
            )
            conn.commit()

    def get_trade_attributions(
        self,
        user_id: str,
        signatures: List[str],
        *,
        chain: str = "solana",
    ) -> Dict[str, Dict[str, Any]]:
        clean = list(dict.fromkeys(str(sig or "").strip() for sig in signatures if str(sig or "").strip()))
        if not clean:
            return {}
        placeholders = ",".join("?" for _ in clean)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM trade_attributions
                WHERE chain = ? AND user_id = ? AND signature IN ({placeholders})
                """,
                (chain, user_id, *clean),
            ).fetchall()
        return {str(row["signature"]): dict(row) for row in rows}

    # --- session summaries ---
    def get_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM session_summaries WHERE session_id = ?", (session_id,)
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["state"] = json.loads(data.pop("state_json") or "{}")
        except Exception:
            data["state"] = {}
            data.pop("state_json", None)
        return data

    def upsert_session_summary(
        self,
        session_id: str,
        *,
        summary: str,
        state: Dict[str, Any],
        summarized_through_message_id: int,
        token_count: int,
        version: int = 1,
    ) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO session_summaries (
                    session_id, summary, state_json, summarized_through_message_id,
                    token_count, version, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    summary = excluded.summary,
                    state_json = excluded.state_json,
                    summarized_through_message_id = excluded.summarized_through_message_id,
                    token_count = excluded.token_count,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    summary,
                    json.dumps(state or {}, ensure_ascii=False),
                    int(summarized_through_message_id),
                    int(token_count),
                    int(version),
                    now,
                ),
            )
            conn.commit()

    # --- long-term memory ---
    @staticmethod
    def _decode_memory_row(row: sqlite3.Row | Dict[str, Any]) -> Dict[str, Any]:
        data = dict(row)
        try:
            data["structured_value"] = json.loads(data.get("structured_value") or "{}")
        except Exception:
            data["structured_value"] = {}
        return data

    def upsert_memory(
        self,
        *,
        memory_id: str,
        owner_id: str,
        namespace: str,
        memory_type: str,
        content: str,
        memory_key: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        asset_symbol: Optional[str] = None,
        asset_mint: Optional[str] = None,
        source_session_id: Optional[str] = None,
        source_message_id: Optional[int] = None,
        confidence: float = 1.0,
        importance: float = 0.5,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            if memory_key:
                duplicate = conn.execute(
                    """
                    SELECT * FROM user_memories
                    WHERE owner_id = ? AND namespace = ? AND memory_type = ?
                      AND memory_key = ? AND content = ? AND status = 'active'
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (owner_id, namespace, memory_type, memory_key, content),
                ).fetchone()
                if duplicate:
                    conn.execute(
                        "UPDATE user_memories SET updated_at = ?, last_used_at = ? WHERE id = ?",
                        (now, now, duplicate["id"]),
                    )
                    conn.commit()
                    result = self._decode_memory_row(duplicate)
                    result["deduplicated"] = True
                    return result
                conn.execute(
                    """
                    UPDATE user_memories SET status = 'superseded', updated_at = ?
                    WHERE owner_id = ? AND namespace = ? AND memory_type = ?
                      AND memory_key = ? AND status = 'active'
                    """,
                    (now, owner_id, namespace, memory_type, memory_key),
                )
            conn.execute(
                """
                INSERT INTO user_memories (
                    id, owner_id, namespace, memory_type, memory_key, content,
                    structured_value, asset_symbol, asset_mint, source_session_id,
                    source_message_id, confidence, importance, status, created_at,
                    updated_at, expires_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, NULL)
                """,
                (
                    memory_id,
                    owner_id,
                    namespace,
                    memory_type,
                    memory_key,
                    content,
                    json.dumps(structured_value or {}, ensure_ascii=False),
                    asset_symbol,
                    asset_mint,
                    source_session_id,
                    source_message_id,
                    float(confidence),
                    float(importance),
                    now,
                    now,
                    expires_at,
                ),
            )
            row = conn.execute("SELECT * FROM user_memories WHERE id = ?", (memory_id,)).fetchone()
            conn.commit()
        return self._decode_memory_row(row) if row else {}

    def get_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_memories WHERE id = ? AND owner_id = ?",
                (memory_id, owner_id),
            ).fetchone()
        return self._decode_memory_row(row) if row else None

    def list_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        memory_type: Optional[str] = None,
        status: str = "active",
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = ["owner_id = ?"]
        params: List[Any] = [owner_id]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if memory_type:
            clauses.append("memory_type = ?")
            params.append(memory_type)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if status == "active":
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(_utc_now_iso())
        params.append(max(1, min(int(limit), 500)))
        sql = (
            "SELECT * FROM user_memories WHERE "
            + " AND ".join(clauses)
            + " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        )
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._decode_memory_row(row) for row in rows]

    def search_memories(
        self,
        owner_id: str,
        query: str,
        *,
        namespace: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        terms = [part for part in str(query or "").replace("\x00", " ").split() if part]
        if not terms:
            return []
        match_query = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms[:20])
        clauses = ["m.owner_id = ?", "m.status = 'active'", "(m.expires_at IS NULL OR m.expires_at > ?)"]
        params: List[Any] = [match_query, owner_id, _utc_now_iso()]
        if namespace:
            clauses.append("m.namespace = ?")
            params.append(namespace)
        params.append(max(1, min(int(limit), 200)))
        rows: List[sqlite3.Row] = []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT m.*, bm25(user_memories_fts) AS rank
                    FROM user_memories_fts
                    JOIN user_memories m ON m.id = user_memories_fts.id
                    WHERE user_memories_fts MATCH ? AND """
                    + " AND ".join(clauses)
                    + " ORDER BY rank ASC, m.importance DESC LIMIT ?",
                    params,
                ).fetchall()
        except sqlite3.OperationalError:
            # FTS is an optimization; correctness is preserved by the bounded scan below.
            rows = []

        results = [self._decode_memory_row(row) for row in rows]
        # unicode61 does not segment every CJK phrase usefully. Merge a bounded substring
        # scan so Chinese memory queries remain correct while FTS handles the common path.
        if len(results) < limit:
            lowered = [term.lower() for term in terms]
            seen = {str(item.get("id")) for item in results}
            for item in self.list_memories(owner_id, namespace=namespace, limit=200):
                if str(item.get("id")) in seen:
                    continue
                haystack = " ".join(
                    str(item.get(key) or "")
                    for key in ("content", "memory_key", "asset_symbol", "asset_mint")
                ).lower()
                if any(term in haystack for term in lowered):
                    results.append(item)
                    seen.add(str(item.get("id")))
                    if len(results) >= limit:
                        break
        return results[:limit]

    def update_memory(
        self,
        owner_id: str,
        memory_id: str,
        *,
        content: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        importance: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        current = self.get_memory(owner_id, memory_id)
        if not current or current.get("status") != "active":
            return None
        fields: List[str] = ["updated_at = ?"]
        params: List[Any] = [_utc_now_iso()]
        if content is not None:
            fields.append("content = ?")
            params.append(content)
        if structured_value is not None:
            fields.append("structured_value = ?")
            params.append(json.dumps(structured_value, ensure_ascii=False))
        if importance is not None:
            fields.append("importance = ?")
            params.append(float(importance))
        if expires_at is not None:
            fields.append("expires_at = ?")
            params.append(expires_at or None)
        params.extend([memory_id, owner_id])
        with self._connect() as conn:
            conn.execute(
                f"UPDATE user_memories SET {', '.join(fields)} WHERE id = ? AND owner_id = ?",
                params,
            )
            conn.commit()
        return self.get_memory(owner_id, memory_id)

    def forget_memory(self, owner_id: str, memory_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE user_memories SET status = 'deleted', updated_at = ?
                WHERE id = ? AND owner_id = ? AND status = 'active'
                """,
                (_utc_now_iso(), memory_id, owner_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def forget_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        query: Optional[str] = None,
    ) -> int:
        clauses = ["owner_id = ?", "status = 'active'"]
        params: List[Any] = [owner_id]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if query:
            clauses.append("(content LIKE ? OR memory_key LIKE ? OR asset_symbol LIKE ?)")
            pattern = f"%{query}%"
            params.extend([pattern, pattern, pattern])
        params.insert(0, _utc_now_iso())
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE user_memories SET status = 'deleted', updated_at = ? WHERE "
                + " AND ".join(clauses),
                params,
            )
            conn.commit()
        return int(cursor.rowcount)

    def touch_memories(self, owner_id: str, memory_ids: List[str]) -> None:
        ids = [item for item in memory_ids if item]
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE user_memories SET last_used_at = ? WHERE owner_id = ? AND id IN ({placeholders})",
                [_utc_now_iso(), owner_id, *ids],
            )
            conn.commit()

    # --- price alerts / notifications ---
    def create_price_alert(
        self,
        *,
        alert_id: str,
        user_id: str,
        mint: str,
        symbol: str,
        direction: str,
        threshold_usd: float,
        last_price_usd: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO price_alerts (
                    id, user_id, mint, symbol, direction, threshold_usd, status,
                    one_shot, last_price_usd, consecutive_hits, created_at,
                    updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', 1, ?, 0, ?, ?, ?)
                """,
                (
                    alert_id, user_id, mint, symbol, direction, float(threshold_usd),
                    last_price_usd, now, now, expires_at,
                ),
            )
            row = conn.execute("SELECT * FROM price_alerts WHERE id = ?", (alert_id,)).fetchone()
            conn.commit()
        return dict(row) if row else {}

    def get_price_alert(self, user_id: str, alert_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_price_alerts(self, user_id: str, *, limit: int = 100) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE user_id = ? AND status IN ('active', 'paused')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, user_id, now),
            )
            rows = conn.execute(
                "SELECT * FROM price_alerts WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, max(1, min(int(limit), 200))),
            ).fetchall()
            conn.commit()
        return [dict(row) for row in rows]

    def list_active_price_alerts(self) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE status IN ('active', 'paused')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, now),
            )
            rows = conn.execute(
                """
                SELECT * FROM price_alerts
                WHERE status = 'active' AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY mint, created_at
                """,
                (now,),
            ).fetchall()
            conn.commit()
        return [dict(row) for row in rows]

    def set_price_alert_status(
        self, user_id: str, alert_id: str, status: str
    ) -> Optional[Dict[str, Any]]:
        if status not in {"active", "paused", "cancelled"}:
            return None
        allowed_from = {
            "active": ("paused",),
            "paused": ("active",),
            "cancelled": ("active", "paused"),
        }[status]
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in allowed_from)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND user_id = ? AND status IN ('active', 'paused')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, alert_id, user_id, now),
            )
            cursor = conn.execute(
                f"""
                UPDATE price_alerts SET status = ?, consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND user_id = ? AND status IN ({placeholders})
                """,
                (status, now, alert_id, user_id, *allowed_from),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
            conn.commit()
        return dict(row) if cursor.rowcount and row else None

    def process_price_sample(
        self, alert_id: str, price_usd: float, *, required_hits: int = 2
    ) -> Optional[Dict[str, Any]]:
        """原子记录采样；连续命中后只生成一次通知。"""
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND status = 'active'
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, alert_id, now),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND status = 'active'",
                (alert_id,),
            ).fetchone()
            if not row:
                conn.commit()
                return None
            data = dict(row)
            direction = str(data.get("direction") or "")
            threshold = float(data.get("threshold_usd") or 0)
            met = price_usd <= threshold if direction == "below" else price_usd >= threshold
            hits = int(data.get("consecutive_hits") or 0) + 1 if met else 0
            if hits < max(1, int(required_hits)):
                conn.execute(
                    """
                    UPDATE price_alerts SET last_price_usd = ?, consecutive_hits = ?, updated_at = ?
                    WHERE id = ? AND status = 'active'
                    """,
                    (float(price_usd), hits, now, alert_id),
                )
                conn.commit()
                return None

            cursor = conn.execute(
                """
                UPDATE price_alerts
                SET last_price_usd = ?, consecutive_hits = ?, status = 'triggered',
                    triggered_at = ?, updated_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (float(price_usd), hits, now, now, alert_id),
            )
            if cursor.rowcount != 1:
                conn.commit()
                return None
            symbol = str(data.get("symbol") or "代币")
            direction_label = "跌破" if direction == "below" else "涨破"
            title = f"{symbol} 价格提醒"
            body = f"{symbol} 已{direction_label} ${threshold:g}，当前约 ${price_usd:g}。"
            notification_id = f"{alert_id}:triggered"
            payload = {
                "alert_id": alert_id,
                "symbol": symbol,
                "mint": data.get("mint"),
                "price_usd": float(price_usd),
                "threshold_usd": threshold,
                "direction": direction,
                "url": "/chat",
            }
            conn.execute(
                """
                INSERT OR IGNORE INTO alert_notifications (
                    id, alert_id, user_id, title, body, payload, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    notification_id, alert_id, data["user_id"], title, body,
                    json.dumps(payload, ensure_ascii=False), now,
                ),
            )
            conn.commit()
        return {
            "id": notification_id,
            "alert_id": alert_id,
            "user_id": data["user_id"],
            "title": title,
            "body": body,
            "payload": payload,
            "created_at": now,
            "read_at": None,
        }

    def list_alert_notifications(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50
    ) -> List[Dict[str, Any]]:
        unread = " AND read_at IS NULL" if unread_only else ""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM alert_notifications WHERE user_id = ?"
                + unread
                + " ORDER BY created_at DESC LIMIT ?",
                (user_id, max(1, min(int(limit), 100))),
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.get("payload") or "{}")
            except Exception:
                item["payload"] = {}
            result.append(item)
        return result

    def mark_alert_notification_read(self, user_id: str, notification_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE alert_notifications SET read_at = COALESCE(read_at, ?)
                WHERE id = ? AND user_id = ?
                """,
                (_utc_now_iso(), notification_id, user_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def mark_all_alert_notifications_read(self, user_id: str) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE alert_notifications SET read_at = ?
                WHERE user_id = ? AND read_at IS NULL
                """,
                (_utc_now_iso(), user_id),
            )
            conn.commit()
        return int(cursor.rowcount)

    def upsert_push_subscription(
        self, *, user_id: str, endpoint: str, p256dh: str, auth: str
    ) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO push_subscriptions (
                    endpoint, user_id, p256dh, auth, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(endpoint) DO UPDATE SET
                    user_id = excluded.user_id,
                    p256dh = excluded.p256dh,
                    auth = excluded.auth,
                    updated_at = excluded.updated_at
                """,
                (endpoint, user_id, p256dh, auth, now, now),
            )
            conn.commit()

    def list_push_subscriptions(self, user_id: str) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM push_subscriptions WHERE user_id = ?", (user_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_push_subscription(self, user_id: str, endpoint: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                (user_id, endpoint),
            )
            conn.commit()
        return cursor.rowcount > 0

    def get_app_meta(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_app_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
                (key, value),
            )
            conn.commit()

    # --- immutable/domain events ---
    def record_memory_event(
        self,
        *,
        event_id: str,
        owner_id: str,
        namespace: str,
        event_type: str,
        payload: Dict[str, Any],
        event_key: Optional[str] = None,
        session_id: Optional[str] = None,
        transaction_signature: Optional[str] = None,
        occurred_at: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        timestamp = occurred_at or _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO memory_events (
                    id, owner_id, namespace, event_type, event_key, payload,
                    session_id, transaction_signature, occurred_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    owner_id,
                    namespace,
                    event_type,
                    event_key,
                    json.dumps(payload or {}, ensure_ascii=False),
                    session_id,
                    transaction_signature,
                    timestamp,
                    expires_at,
                ),
            )
            if event_key:
                row = conn.execute(
                    "SELECT * FROM memory_events WHERE owner_id = ? AND namespace = ? AND event_key = ?",
                    (owner_id, namespace, event_key),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM memory_events WHERE id = ?", (event_id,)).fetchone()
            conn.commit()
        data = dict(row) if row else {}
        if data:
            try:
                data["payload"] = json.loads(data.get("payload") or "{}")
            except Exception:
                data["payload"] = {}
        return data

    def list_memory_events(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses = ["owner_id = ?", "(expires_at IS NULL OR expires_at > ?)"]
        params: List[Any] = [owner_id, _utc_now_iso()]
        if namespace:
            clauses.append("namespace = ?")
            params.append(namespace)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        params.append(max(1, min(int(limit), 200)))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_events WHERE "
                + " AND ".join(clauses)
                + " ORDER BY occurred_at DESC LIMIT ?",
                params,
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            try:
                data["payload"] = json.loads(data.get("payload") or "{}")
            except Exception:
                data["payload"] = {}
            out.append(data)
        return out


class TradingProfileAdapter:
    """与 `UserProfileStore` 的 get/set/update 兼容，供 `app.py` 注入。"""

    def __init__(self, storage: TradingStorage):
        self._s = storage

    def get(self, user_id: str) -> Optional[UserProfile]:
        return self._s.get_profile(user_id)

    def set(self, profile: UserProfile) -> None:
        self._s.set_profile(profile)

    def update(self, user_id: str, **kwargs: Any) -> UserProfile:
        return self._s.update_profile(user_id, **kwargs)
