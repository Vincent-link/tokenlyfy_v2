"""Profiles persistence."""

from __future__ import annotations
import json
import logging
import os
from dataclasses import asdict
from typing import Any, Optional
from hello_agents.models.profile import UserProfile
from hello_agents.infrastructure.paths import profile_directory as _profile_dir
from hello_agents.infrastructure.database import Repository, acquire_write_lock

logger = logging.getLogger(__name__)


class ProfilesRepository(Repository):
    def _migrate_json_profiles_once(self) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'json_profiles_migrated'"
            ).fetchone()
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
                with self.connect() as conn:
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
                            json.dumps(
                                d.get("wallet_connections", []), ensure_ascii=False
                            ),
                            json.dumps(
                                d.get("wallet_balance_snapshot", {}), ensure_ascii=False
                            ),
                            json.dumps(
                                d.get("wallet_positions_snapshot", {}),
                                ensure_ascii=False,
                            ),
                            json.dumps(
                                d.get("wallet_tokens_snapshot", {}), ensure_ascii=False
                            ),
                            d.get("wallet_synced_at", "") or "",
                        ),
                    )
                    conn.commit()
                count += 1
            except Exception as e:
                logger.warning(
                    "profile_migration_failed exception_type=%s",
                    type(e).__name__,
                )
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO app_meta (key, value) VALUES ('json_profiles_migrated', '1') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            )
            conn.commit()
        if count:
            logger.info(
                "已从 JSON 迁移 %s 条用户画像到 SQLite: %s", count, self.db_path
            )

    @staticmethod
    def _row_to_profile(row: Any) -> UserProfile:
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
            wallet_balance_snapshot=json.loads(
                row["wallet_balance_snapshot"] or "{}"
            ),
            wallet_positions_snapshot=json.loads(pos_raw or "{}"),
            wallet_tokens_snapshot=json.loads(tok_raw or "{}"),
            wallet_synced_at=row["wallet_synced_at"] or "",
        )

    @staticmethod
    def _write_profile(conn: Any, profile: UserProfile) -> None:
        d = asdict(profile)
        conn.execute(
            """
            INSERT INTO user_profiles (
                user_id, coins, timeframe, risk_preference, notes,
                wallet_connections, wallet_balance_snapshot, wallet_positions_snapshot,
                wallet_tokens_snapshot, wallet_synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                coins = excluded.coins,
                timeframe = excluded.timeframe,
                risk_preference = excluded.risk_preference,
                notes = excluded.notes,
                wallet_connections = excluded.wallet_connections,
                wallet_balance_snapshot = excluded.wallet_balance_snapshot,
                wallet_positions_snapshot = excluded.wallet_positions_snapshot,
                wallet_tokens_snapshot = excluded.wallet_tokens_snapshot,
                wallet_synced_at = excluded.wallet_synced_at
            """,
            (
                profile.user_id,
                json.dumps(d["coins"], ensure_ascii=False),
                d["timeframe"],
                d["risk_preference"],
                d["notes"],
                json.dumps(d["wallet_connections"], ensure_ascii=False),
                json.dumps(d["wallet_balance_snapshot"], ensure_ascii=False),
                json.dumps(
                    d.get("wallet_positions_snapshot", {}), ensure_ascii=False
                ),
                json.dumps(d.get("wallet_tokens_snapshot", {}), ensure_ascii=False),
                d["wallet_synced_at"],
            ),
        )

    def get_profile(self, user_id: str) -> Optional[UserProfile]:
        try:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)
                ).fetchone()
            if not row:
                return None
            return self._row_to_profile(row)
        except Exception as e:
            logger.debug(
                "profile_read_failed exception_type=%s",
                type(e).__name__,
            )
            return None

    def set_profile(self, profile: UserProfile) -> None:
        with self.connect() as conn:
            self._write_profile(conn, profile)
            conn.commit()

    def update_profile(self, user_id: str, **kwargs: Any) -> UserProfile:
        with self.connect() as conn:
            acquire_write_lock(conn, f"profile:{user_id}")
            row = conn.execute(
                "SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)
            ).fetchone()
            profile = (
                self._row_to_profile(row) if row is not None else UserProfile(user_id=user_id)
            )
            for k, v in kwargs.items():
                if hasattr(profile, k):
                    setattr(profile, k, v)
            self._write_profile(conn, profile)
            conn.commit()
        return profile
