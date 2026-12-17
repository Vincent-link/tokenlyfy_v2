"""Profiles persistence."""

from __future__ import annotations
import json
import logging
import os
from dataclasses import asdict
from typing import Any, Optional
from sqlalchemy import select
from hello_agents.models.profile import UserProfile
from hello_agents.infrastructure.paths import profile_directory as _profile_dir
from hello_agents.infrastructure.database import (
    Repository,
    acquire_write_lock,
    dialect_insert,
)
from hello_agents.infrastructure.tables import app_meta, user_profiles

logger = logging.getLogger(__name__)


class ProfilesRepository(Repository):
    def _migrate_json_profiles_once(self) -> None:
        with self.connect() as conn:
            row = conn.execute(
                select(app_meta.c.value).where(app_meta.c.key == "json_profiles_migrated")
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
                    stmt = (
                        dialect_insert(conn, user_profiles)
                        .values(
                            user_id=uid,
                            coins=json.dumps(d.get("coins", []), ensure_ascii=False),
                            timeframe=d.get("timeframe", "") or "",
                            risk_preference=d.get("risk_preference", "") or "",
                            notes=d.get("notes", "") or "",
                            wallet_connections=json.dumps(
                                d.get("wallet_connections", []), ensure_ascii=False
                            ),
                            wallet_balance_snapshot=json.dumps(
                                d.get("wallet_balance_snapshot", {}), ensure_ascii=False
                            ),
                            wallet_positions_snapshot=json.dumps(
                                d.get("wallet_positions_snapshot", {}),
                                ensure_ascii=False,
                            ),
                            wallet_tokens_snapshot=json.dumps(
                                d.get("wallet_tokens_snapshot", {}), ensure_ascii=False
                            ),
                            wallet_synced_at=d.get("wallet_synced_at", "") or "",
                        )
                        .on_conflict_do_nothing()
                    )
                    conn.execute(stmt)
                    conn.commit()
                count += 1
            except Exception as e:
                logger.warning(
                    "profile_migration_failed exception_type=%s",
                    type(e).__name__,
                )
        with self.connect() as conn:
            meta_stmt = dialect_insert(conn, app_meta).values(
                key="json_profiles_migrated", value="1"
            )
            meta_stmt = meta_stmt.on_conflict_do_update(
                index_elements=[app_meta.c.key],
                set_={"value": meta_stmt.excluded.value},
            )
            conn.execute(meta_stmt)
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
        values = {
            "user_id": profile.user_id,
            "coins": json.dumps(d["coins"], ensure_ascii=False),
            "timeframe": d["timeframe"],
            "risk_preference": d["risk_preference"],
            "notes": d["notes"],
            "wallet_connections": json.dumps(
                d["wallet_connections"], ensure_ascii=False
            ),
            "wallet_balance_snapshot": json.dumps(
                d["wallet_balance_snapshot"], ensure_ascii=False
            ),
            "wallet_positions_snapshot": json.dumps(
                d.get("wallet_positions_snapshot", {}), ensure_ascii=False
            ),
            "wallet_tokens_snapshot": json.dumps(
                d.get("wallet_tokens_snapshot", {}), ensure_ascii=False
            ),
            "wallet_synced_at": d["wallet_synced_at"],
        }
        stmt = dialect_insert(conn, user_profiles).values(**values)
        update_cols = (
            "coins",
            "timeframe",
            "risk_preference",
            "notes",
            "wallet_connections",
            "wallet_balance_snapshot",
            "wallet_positions_snapshot",
            "wallet_tokens_snapshot",
            "wallet_synced_at",
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[user_profiles.c.user_id],
            set_={col: getattr(stmt.excluded, col) for col in update_cols},
        )
        conn.execute(stmt)

    def get_profile(self, user_id: str) -> Optional[UserProfile]:
        try:
            stmt = select(user_profiles).where(user_profiles.c.user_id == user_id)
            with self.connect() as conn:
                row = conn.execute(stmt).fetchone()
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
        stmt = select(user_profiles).where(user_profiles.c.user_id == user_id)
        with self.connect() as conn:
            acquire_write_lock(conn, f"profile:{user_id}")
            row = conn.execute(stmt).fetchone()
            profile = (
                self._row_to_profile(row)
                if row is not None
                else UserProfile(user_id=user_id)
            )
            for k, v in kwargs.items():
                if hasattr(profile, k):
                    setattr(profile, k, v)
            self._write_profile(conn, profile)
            conn.commit()
        return profile
