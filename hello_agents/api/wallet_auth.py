"""Solana Web3 登录：nonce + ed25519 签名校验 + Bearer session token。"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import base58
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

NONCE_TTL_MINUTES = int(__import__("os").getenv("WALLET_AUTH_NONCE_TTL_MINUTES", "10"))
SESSION_TTL_DAYS = int(__import__("os").getenv("WALLET_AUTH_SESSION_TTL_DAYS", "7"))
APP_NAME = __import__("os").getenv("WALLET_AUTH_APP_NAME", "Tokenlyfy")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def build_sign_in_message(address: str, nonce: str, origin: str = "", chain_id: str = "solana:mainnet") -> str:
    """SIWS 风格登录文案；前后端必须签名同一字符串。"""
    issued_at = _iso(_utc_now())
    origin_line = origin.strip() or "https://tokenlyfy.local"
    return (
        f"{APP_NAME} wants you to sign in with your Solana account:\n"
        f"{address}\n\n"
        f"URI: {origin_line}\n"
        f"Version: 1\n"
        f"Chain ID: {chain_id}\n"
        f"Nonce: {nonce}\n"
        f"Issued At: {issued_at}"
    )


def verify_solana_signature(address: str, message: str, signature_b58: str) -> bool:
    """校验 Phantom 返回的 detached ed25519 签名。"""
    if not address or not message or not signature_b58:
        return False
    try:
        pubkey_bytes = base58.b58decode(address)
        sig_bytes = base58.b58decode(signature_b58.strip())
        if len(pubkey_bytes) != 32 or len(sig_bytes) != 64:
            return False
        msg_bytes = message.encode("utf-8")
        verify_key = VerifyKey(pubkey_bytes)
        verify_key.verify(msg_bytes, sig_bytes)
        return True
    except (BadSignatureError, ValueError):
        return False


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


def new_auth_token() -> str:
    return secrets.token_urlsafe(32)


class WalletAuthStore:
    """nonce 与 session 持久化（SQLite）。"""

    def __init__(self, storage: Any):
        self._s = storage
        self._init_schema()

    def _init_schema(self) -> None:
        with self._s._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS wallet_auth_nonces (
                    address TEXT PRIMARY KEY,
                    nonce TEXT NOT NULL,
                    message TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wallet_auth_sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    address TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wallet_auth_sessions_user ON wallet_auth_sessions(user_id);
                """
            )
            conn.commit()

    def _purge_expired(self) -> None:
        now = _iso(_utc_now())
        with self._s._connect() as conn:
            conn.execute("DELETE FROM wallet_auth_nonces WHERE expires_at < ?", (now,))
            conn.execute("DELETE FROM wallet_auth_sessions WHERE expires_at < ?", (now,))
            conn.commit()

    def create_nonce(self, address: str, origin: str = "") -> Dict[str, str]:
        self._purge_expired()
        addr = address.strip()
        nonce = new_nonce()
        message = build_sign_in_message(addr, nonce, origin=origin)
        expires = _utc_now() + timedelta(minutes=NONCE_TTL_MINUTES)
        with self._s._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO wallet_auth_nonces (address, nonce, message, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (addr, nonce, message, _iso(expires)),
            )
            conn.commit()
        return {"address": addr, "nonce": nonce, "message": message, "expires_at": _iso(expires)}

    def validate_signed_message(self, address: str, message: str) -> bool:
        """确认 message 与未过期 nonce 记录一致。"""
        self._purge_expired()
        addr = address.strip()
        with self._s._connect() as conn:
            row = conn.execute(
                "SELECT message, expires_at FROM wallet_auth_nonces WHERE address = ?",
                (addr,),
            ).fetchone()
        if not row:
            return False
        if row["expires_at"] < _iso(_utc_now()):
            return False
        return (row["message"] or "") == (message or "")

    def consume_nonce(self, address: str) -> None:
        with self._s._connect() as conn:
            conn.execute("DELETE FROM wallet_auth_nonces WHERE address = ?", (address.strip(),))
            conn.commit()

    def create_session(self, user_id: str, address: str) -> Dict[str, str]:
        self._purge_expired()
        token = new_auth_token()
        now = _utc_now()
        expires = now + timedelta(days=SESSION_TTL_DAYS)
        with self._s._connect() as conn:
            conn.execute(
                """
                INSERT INTO wallet_auth_sessions (token, user_id, address, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token, user_id, address.strip(), _iso(now), _iso(expires)),
            )
            conn.commit()
        return {"auth_token": token, "expires_at": _iso(expires)}

    def get_session(self, token: str) -> Optional[Dict[str, str]]:
        if not token:
            return None
        self._purge_expired()
        with self._s._connect() as conn:
            row = conn.execute(
                "SELECT token, user_id, address, expires_at FROM wallet_auth_sessions WHERE token = ?",
                (token.strip(),),
            ).fetchone()
        if not row:
            return None
        if row["expires_at"] < _iso(_utc_now()):
            return None
        return {
            "token": row["token"],
            "user_id": row["user_id"],
            "address": row["address"],
            "expires_at": row["expires_at"],
        }

    def revoke_token(self, token: str) -> None:
        with self._s._connect() as conn:
            conn.execute("DELETE FROM wallet_auth_sessions WHERE token = ?", (token.strip(),))
            conn.commit()


def extract_bearer_token(headers: Any) -> Optional[str]:
    if not hasattr(headers, "get"):
        return None
    auth = headers.get("authorization") or headers.get("Authorization")
    if auth and isinstance(auth, str):
        parts = auth.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    token = headers.get("x-auth-token")
    return str(token).strip() if token else None


def require_auth_user(headers: Any, auth_store: WalletAuthStore) -> Tuple[Optional[str], Optional[str]]:
    """
    返回 (user_id, error_message)。
    error_message 非空表示未授权。
    """
    token = extract_bearer_token(headers)
    if not token:
        return None, "缺少登录凭证，请先使用 Phantom 签名登录"
    session = auth_store.get_session(token)
    if not session:
        return None, "登录已过期或无效，请重新签名登录"
    return session["user_id"], None
