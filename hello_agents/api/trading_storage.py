"""交易 API 专用 SQLite：用户画像 + 会话消息；可选从 JSON profile 文件迁移。"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from hello_agents.assistants.user_profile import UserProfile, _profile_dir

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TradingStorage:
    """user_profiles + chat_sessions + chat_messages"""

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
                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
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
                "SELECT role, content, meta FROM chat_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item: Dict[str, Any] = {"role": r["role"], "content": r["content"]}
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
    ) -> None:
        """pairs: (role, content, meta_json_or_none)。meta 仅用于助手气泡的 UI（quick_actions、deposit_card）。"""
        now = _utc_now_iso()
        with self._connect() as conn:
            for tup in pairs:
                role = tup[0]
                content = tup[1]
                meta = tup[2] if len(tup) > 2 else None
                conn.execute(
                    "INSERT INTO chat_messages (session_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                    (session_id, role, content, meta, now),
                )
            conn.execute(
                "UPDATE chat_sessions SET updated_at = ? WHERE session_id = ?", (now, session_id)
            )
            conn.commit()

    def list_sessions(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT session_id, title, created_at, updated_at FROM chat_sessions
                WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def count_messages(self, session_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM chat_messages WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row["c"]) if row else 0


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
