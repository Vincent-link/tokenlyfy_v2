"""SQLite 用户认证存储（email / Google）。"""

from __future__ import annotations

import os
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


def _default_db_path() -> str:
    return os.getenv("AUTH_DB_PATH", "memory_data/auth.db")


@dataclass
class AuthUser:
    id: str
    email: str
    password_hash: Optional[str]
    google_sub: Optional[str]
    created_at: str


class AuthStore:
    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or _default_db_path()
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT,
                    google_sub TEXT UNIQUE,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def new_user_id() -> str:
        return "auth_" + uuid.uuid4().hex[:16]

    def get_by_id(self, user_id: str) -> Optional[AuthUser]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._row_to_user(row) if row else None

    def get_by_email(self, email: str) -> Optional[AuthUser]:
        normalized = email.strip().lower()
        if not normalized:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE",
                (normalized,),
            ).fetchone()
        return self._row_to_user(row) if row else None

    def get_by_google_sub(self, google_sub: str) -> Optional[AuthUser]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE google_sub = ?", (google_sub,)).fetchone()
        return self._row_to_user(row) if row else None

    def create_email_user(self, email: str, password_hash: str) -> AuthUser:
        normalized = email.strip().lower()
        user_id = self.new_user_id()
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, email, password_hash, google_sub, created_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (user_id, normalized, password_hash, created_at),
            )
            conn.commit()
        return AuthUser(
            id=user_id,
            email=normalized,
            password_hash=password_hash,
            google_sub=None,
            created_at=created_at,
        )

    def create_or_link_google_user(self, email: str, google_sub: str) -> AuthUser:
        normalized = email.strip().lower()
        existing_sub = self.get_by_google_sub(google_sub)
        if existing_sub:
            return existing_sub
        by_email = self.get_by_email(normalized)
        if by_email:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE users SET google_sub = ? WHERE id = ?",
                    (google_sub, by_email.id),
                )
                conn.commit()
            return AuthUser(
                id=by_email.id,
                email=by_email.email,
                password_hash=by_email.password_hash,
                google_sub=google_sub,
                created_at=by_email.created_at,
            )
        user_id = self.new_user_id()
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, email, password_hash, google_sub, created_at)
                VALUES (?, ?, NULL, ?, ?)
                """,
                (user_id, normalized, google_sub, created_at),
            )
            conn.commit()
        return AuthUser(
            id=user_id,
            email=normalized,
            password_hash=None,
            google_sub=google_sub,
            created_at=created_at,
        )

    def _row_to_user(self, row: Any) -> AuthUser:
        return AuthUser(
            id=str(row["id"]),
            email=str(row["email"]),
            password_hash=row["password_hash"],
            google_sub=row["google_sub"],
            created_at=str(row["created_at"]),
        )

    def public_dict(self, user: AuthUser) -> Dict[str, str]:
        return {"id": user.id, "email": user.email, "created_at": user.created_at}
