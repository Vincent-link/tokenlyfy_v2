"""Solana Web3 登录：nonce + ed25519 签名校验 + Bearer session token。"""

from __future__ import annotations

import asyncio
import secrets
import hashlib
import json
import os
from http.cookies import SimpleCookie
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Optional, Tuple
from urllib.parse import urlsplit

import base58
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey
from hello_agents.infrastructure.database import acquire_write_lock

NONCE_TTL_MINUTES = int(os.getenv("WALLET_AUTH_NONCE_TTL_MINUTES", "10"))
SESSION_TTL_DAYS = int(os.getenv("WALLET_AUTH_SESSION_TTL_DAYS", "7"))
SESSION_IDLE_TTL_MINUTES = max(1, int(os.getenv("WALLET_AUTH_IDLE_TTL_MINUTES", "60")))
SESSION_TOUCH_INTERVAL_SECONDS = max(
    0, int(os.getenv("WALLET_AUTH_TOUCH_INTERVAL_SECONDS", "300"))
)
APP_NAME = os.getenv("WALLET_AUTH_APP_NAME", "Noa")
SIWS_STATEMENT = os.getenv(
    "WALLET_AUTH_STATEMENT",
    "Sign in to Noa. This request does not trigger a blockchain transaction or gas fee.",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def build_sign_in_message(
    address: str,
    nonce: str,
    origin: str = "",
    chain_id: str = "solana:mainnet",
    *,
    issued_at: str | None = None,
    expiration_time: str | None = None,
    statement: str = SIWS_STATEMENT,
) -> str:
    """Build the canonical legacy SIWS message matching Wallet Standard fields."""
    origin_line = origin.strip().rstrip("/") or "https://noa.local"
    domain = urlsplit(origin_line).netloc or origin_line
    issued = issued_at or _iso(_utc_now())
    message = (
        f"{domain} wants you to sign in with your Solana account:\n"
        f"{address}\n\n"
        f"{statement}\n\n"
        f"URI: {origin_line}\n"
        f"Version: 1\n"
        f"Chain ID: {chain_id}\n"
        f"Nonce: {nonce}\n"
        f"Issued At: {issued}"
    )
    if expiration_time:
        message += f"\nExpiration Time: {expiration_time}"
    return message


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
    # SIWS nonce ABNF is alphanumeric and at least 8 characters.
    return secrets.token_hex(12)


def new_auth_token() -> str:
    return secrets.token_urlsafe(32)


class WalletAuthStore:
    """nonce 与 session 持久化（SQLite）。"""

    def __init__(self, storage: Any, allowed_origins: Optional[Iterable[str]] = None):
        self._s = storage
        configured = allowed_origins or _origins_from_env()
        self._allowed_origins = {_normalise_origin(value) for value in configured if value}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._s.connect() as conn:
            is_postgres = getattr(conn, "dialect", "sqlite") == "postgresql"
            skip_ddl = is_postgres and os.getenv("SKIP_RUNTIME_SCHEMA_INIT", "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            if is_postgres and not skip_ddl:
                acquire_write_lock(conn, "schema:init")
            if not skip_ddl:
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
                        last_seen_at TEXT,
                        expires_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_wallet_auth_sessions_user ON wallet_auth_sessions(user_id);
                    CREATE TABLE IF NOT EXISTS wallet_auth_challenges (
                        challenge_id TEXT PRIMARY KEY,
                        address TEXT NOT NULL,
                        nonce TEXT NOT NULL,
                        message TEXT NOT NULL,
                        sign_in_input TEXT NOT NULL,
                        origin TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_wallet_auth_challenges_address
                        ON wallet_auth_challenges(address, created_at);
                    """
                )
                session_columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(wallet_auth_sessions)").fetchall()
                }
                if "last_seen_at" not in session_columns:
                    conn.execute("ALTER TABLE wallet_auth_sessions ADD COLUMN last_seen_at TEXT")
            # 已存在的登录会话在升级后获得一个完整闲置周期，避免部署瞬间批量退出。
            conn.execute(
                "UPDATE wallet_auth_sessions SET last_seen_at = ? WHERE last_seen_at IS NULL",
                (_iso(_utc_now()),),
            )
            # Pre-hardening releases stored bearer tokens in plaintext.  Keeping
            # a lookup fallback would make any historical database copy a live
            # credential source, so invalidate those legacy sessions at startup.
            conn.execute(
                "DELETE FROM wallet_auth_sessions WHERE token NOT LIKE 'sha256:%'"
            )
            conn.commit()

    def _purge_expired(self) -> None:
        now_dt = _utc_now()
        now = _iso(now_dt)
        idle_cutoff = _iso(now_dt - timedelta(minutes=SESSION_IDLE_TTL_MINUTES))
        with self._s.connect() as conn:
            conn.execute("DELETE FROM wallet_auth_nonces WHERE expires_at < ?", (now,))
            conn.execute("DELETE FROM wallet_auth_challenges WHERE expires_at < ?", (now,))
            conn.execute(
                """
                DELETE FROM wallet_auth_sessions
                WHERE expires_at < ? OR COALESCE(last_seen_at, created_at) < ?
                """,
                (now, idle_cutoff),
            )
            conn.commit()

    def create_nonce(self, address: str, origin: str = "") -> Dict[str, Any]:
        self._purge_expired()
        addr = address.strip()
        if not addr:
            raise ValueError("缺少 Solana 钱包地址")
        try:
            if len(base58.b58decode(addr)) != 32:
                raise ValueError
        except ValueError as exc:
            raise ValueError("Solana 钱包地址格式无效") from exc
        origin_value = self._validated_origin(origin)
        nonce = new_nonce()
        challenge_id = secrets.token_urlsafe(18)
        now = _utc_now()
        issued_at = _iso(now)
        expires = _utc_now() + timedelta(minutes=NONCE_TTL_MINUTES)
        expiration_time = _iso(expires)
        chain_id = os.getenv("WALLET_AUTH_CHAIN_ID", "solana:mainnet")
        domain = urlsplit(origin_value).netloc
        sign_in_input = {
            "domain": domain,
            "address": addr,
            "statement": SIWS_STATEMENT,
            "uri": origin_value,
            "version": "1",
            "chainId": chain_id,
            "nonce": nonce,
            "issuedAt": issued_at,
            "expirationTime": expiration_time,
        }
        message = build_sign_in_message(
            addr,
            nonce,
            origin=origin_value,
            chain_id=chain_id,
            issued_at=issued_at,
            expiration_time=expiration_time,
        )
        with self._s.connect() as conn:
            conn.execute(
                """
                INSERT INTO wallet_auth_challenges (
                    challenge_id, address, nonce, message, sign_in_input, origin,
                    expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    challenge_id,
                    addr,
                    nonce,
                    message,
                    json.dumps(sign_in_input, ensure_ascii=False),
                    origin_value,
                    expiration_time,
                    issued_at,
                ),
            )
            conn.commit()
        return {
            "address": addr,
            "nonce": nonce,
            "message": message,
            "challenge_id": challenge_id,
            "request_id": challenge_id,
            "sign_in_input": sign_in_input,
            "expires_at": expiration_time,
        }

    def validate_signed_message(
        self,
        address: str,
        message: str,
        *,
        challenge_id: str = "",
        origin: str = "",
    ) -> bool:
        """确认 message 与未过期 nonce 记录一致。"""
        self._purge_expired()
        addr = address.strip()
        with self._s.connect() as conn:
            if challenge_id:
                row = conn.execute(
                    """
                    SELECT message, origin, expires_at FROM wallet_auth_challenges
                    WHERE challenge_id = ? AND address = ?
                    """,
                    (challenge_id, addr),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT message, origin, expires_at FROM wallet_auth_challenges
                    WHERE address = ? AND message = ? ORDER BY created_at DESC LIMIT 1
                    """,
                    (addr, message or ""),
                ).fetchone()
        if not row:
            return False
        if row["expires_at"] < _iso(_utc_now()):
            return False
        if origin and _normalise_origin(row["origin"]) != _normalise_origin(origin):
            return False
        return (row["message"] or "") == (message or "")

    def consume_nonce(self, address: str, *, challenge_id: str = "") -> None:
        with self._s.connect() as conn:
            if challenge_id:
                conn.execute(
                    "DELETE FROM wallet_auth_challenges WHERE challenge_id = ? AND address = ?",
                    (challenge_id, address.strip()),
                )
            else:
                conn.execute(
                    "DELETE FROM wallet_auth_challenges WHERE address = ?",
                    (address.strip(),),
                )
            conn.commit()

    def consume_signed_challenge(
        self,
        address: str,
        message: str,
        *,
        challenge_id: str = "",
        origin: str = "",
    ) -> bool:
        """Atomically consume one still-valid, origin-bound signed challenge.

        Signature verification intentionally happens before this database
        operation.  The conditional DELETE is the single-use boundary: when
        concurrent requests present the same valid signature, only the request
        that deletes the row may continue to session creation.
        """

        addr = address.strip()
        expected_message = message or ""
        expected_origin = _normalise_origin(origin)
        now = _iso(_utc_now())
        with self._s.connect() as conn:
            if challenge_id:
                cursor = conn.execute(
                    """
                    DELETE FROM wallet_auth_challenges
                    WHERE challenge_id = ? AND address = ? AND message = ?
                      AND origin = ? AND expires_at >= ?
                    """,
                    (challenge_id, addr, expected_message, expected_origin, now),
                )
            else:
                cursor = conn.execute(
                    """
                    DELETE FROM wallet_auth_challenges
                    WHERE address = ? AND message = ? AND origin = ?
                      AND expires_at >= ?
                    """,
                    (addr, expected_message, expected_origin, now),
                )
            consumed = cursor.rowcount == 1
            conn.commit()
        return consumed

    def create_session(self, user_id: str, address: str) -> Dict[str, str]:
        self._purge_expired()
        token = new_auth_token()
        stored_token = _token_digest(token)
        now = _utc_now()
        expires = now + timedelta(days=SESSION_TTL_DAYS)
        with self._s.connect() as conn:
            conn.execute(
                """
                INSERT INTO wallet_auth_sessions (
                    token, user_id, address, created_at, last_seen_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (stored_token, user_id, address.strip(), _iso(now), _iso(now), _iso(expires)),
            )
            conn.commit()
        return {"auth_token": token, "expires_at": _iso(expires)}

    def get_session(self, token: str, *, touch: bool = False) -> Optional[Dict[str, str]]:
        if not token:
            return None
        # Authentication is a read, not a global DELETE on every API request.
        # Expiry is still enforced here, independently of physical cleanup.
        now_dt = _utc_now()
        now = _iso(now_dt)
        idle_cutoff = _iso(now_dt - timedelta(minutes=SESSION_IDLE_TTL_MINUTES))
        with self._s.connect() as conn:
            row = conn.execute(
                """
                SELECT token, user_id, address, last_seen_at, created_at, expires_at
                FROM wallet_auth_sessions
                WHERE token = ? AND expires_at >= ?
                  AND COALESCE(last_seen_at, created_at) >= ?
                """,
                (_token_digest(token.strip()), now, idle_cutoff),
            ).fetchone()
            if not row:
                return None
            if touch and _should_touch_session(
                row["last_seen_at"] or row["created_at"], now_dt
            ):
                updated = conn.execute(
                    """UPDATE wallet_auth_sessions SET last_seen_at = ?
                    WHERE token = ? AND expires_at >= ?
                      AND COALESCE(last_seen_at, created_at) >= ?""",
                    (now, row["token"], now, idle_cutoff),
                )
                if updated.rowcount != 1:
                    return None
        return {
            "token": token.strip(), "user_id": row["user_id"],
            "address": row["address"], "expires_at": row["expires_at"],
        }

    def revoke_token(self, token: str) -> None:
        with self._s.connect() as conn:
            conn.execute(
                "DELETE FROM wallet_auth_sessions WHERE token = ?",
                (_token_digest(token.strip()),),
            )
            conn.commit()

    def _validated_origin(self, origin: str) -> str:
        value = _normalise_origin(origin)
        if not value:
            if self._allowed_origins:
                return sorted(self._allowed_origins)[0]
            raise ValueError("缺少登录来源 origin")
        parts = urlsplit(value)
        is_loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if parts.scheme != "https" and not (parts.scheme == "http" and is_loopback):
            raise ValueError("钱包登录仅允许 HTTPS 或本机 localhost")
        if self._allowed_origins and value not in self._allowed_origins:
            raise ValueError("登录来源不在服务端允许列表")
        return value


def extract_bearer_token(headers: Any) -> Optional[str]:
    if not hasattr(headers, "get"):
        return None
    auth = headers.get("authorization") or headers.get("Authorization")
    if auth and isinstance(auth, str):
        parts = auth.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            return parts[1].strip()
    token = headers.get("x-auth-token")
    if token:
        return str(token).strip()
    cookie_header = headers.get("cookie") or headers.get("Cookie")
    if cookie_header:
        try:
            cookies = SimpleCookie()
            cookies.load(str(cookie_header))
            session_cookie = cookies.get("tokenlyfy_session")
            if session_cookie and session_cookie.value:
                return session_cookie.value.strip()
        except Exception:
            return None
    return None


def require_auth_user(headers: Any, auth_store: WalletAuthStore) -> Tuple[Optional[str], Optional[str]]:
    """
    返回 (user_id, error_message)。
    error_message 非空表示未授权。
    """
    token = extract_bearer_token(headers)
    if not token:
        return None, "缺少登录凭证，请先使用 Solana 钱包签名登录"
    session = auth_store.get_session(token)
    if not session:
        return None, "登录已过期或无效，请重新签名登录"
    return session["user_id"], None


async def require_auth_user_async(
    headers: Any,
    auth_store: WalletAuthStore,
) -> Tuple[Optional[str], Optional[str]]:
    """Async counterpart to require_auth_user that offloads DB session lookup."""
    token = extract_bearer_token(headers)
    if not token:
        return None, "缺少登录凭证，请先使用 Solana 钱包签名登录"
    session = await asyncio.to_thread(auth_store.get_session, token)
    if not session:
        return None, "登录已过期或无效，请重新签名登录"
    return session["user_id"], None


def _normalise_origin(value: str) -> str:
    return str(value or "").strip().rstrip("/")


def _origins_from_env() -> list[str]:
    raw = os.getenv(
        "WALLET_AUTH_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,https://tokenlyfy.local",
    )
    return [item.strip() for item in raw.split(",") if item.strip()]


def _token_digest(token: str) -> str:
    return "sha256:" + hashlib.sha256(token.encode("utf-8")).hexdigest()


def _should_touch_session(last_seen_raw: Optional[str], now_dt: datetime) -> bool:
    """Throttle last_seen_at updates so frequent heartbeats stay read-only."""
    max_interval = max(0, SESSION_IDLE_TTL_MINUTES * 60 // 4)
    interval_seconds = min(max(0, SESSION_TOUCH_INTERVAL_SECONDS), max_interval)
    if interval_seconds <= 0 or not last_seen_raw:
        return True
    try:
        last_seen_dt = datetime.fromisoformat(str(last_seen_raw))
    except ValueError:
        return True
    if last_seen_dt.tzinfo is None:
        last_seen_dt = last_seen_dt.replace(tzinfo=timezone.utc)
    return (now_dt - last_seen_dt) >= timedelta(seconds=interval_seconds)
