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
from sqlalchemy import delete, func, insert, select, update
from hello_agents.infrastructure.database import (
    acquire_write_lock,
    ensure_tables,
    is_postgres_conn,
    run_sql,
    table_columns,
)
from hello_agents.infrastructure.tables import (
    AUTH_TABLES,
    wallet_auth_challenges,
    wallet_auth_nonces,
    wallet_auth_sessions,
)
from .settings import AppSettings, load_settings

_IMPORT_NONCE_TTL_MINUTES = 10
_IMPORT_SESSION_TTL_DAYS = 7
_IMPORT_SESSION_IDLE_TTL_MINUTES = 60
_IMPORT_SESSION_TOUCH_INTERVAL_SECONDS = 300
_IMPORT_APP_NAME = "Noa"
_IMPORT_SIWS_STATEMENT = (
    "Sign in to Noa. This request does not trigger a blockchain transaction or gas fee."
)

NONCE_TTL_MINUTES = _IMPORT_NONCE_TTL_MINUTES
SESSION_TTL_DAYS = _IMPORT_SESSION_TTL_DAYS
SESSION_IDLE_TTL_MINUTES = _IMPORT_SESSION_IDLE_TTL_MINUTES
SESSION_TOUCH_INTERVAL_SECONDS = _IMPORT_SESSION_TOUCH_INTERVAL_SECONDS
APP_NAME = _IMPORT_APP_NAME
SIWS_STATEMENT = _IMPORT_SIWS_STATEMENT


def get_nonce_ttl_minutes(settings: Optional[AppSettings] = None) -> int:
    if NONCE_TTL_MINUTES != _IMPORT_NONCE_TTL_MINUTES:
        return NONCE_TTL_MINUTES
    return (settings or load_settings()).wallet_auth_nonce_ttl_minutes


def get_session_ttl_days(settings: Optional[AppSettings] = None) -> int:
    if SESSION_TTL_DAYS != _IMPORT_SESSION_TTL_DAYS:
        return SESSION_TTL_DAYS
    return (settings or load_settings()).wallet_auth_session_ttl_days


def get_session_idle_ttl_minutes(settings: Optional[AppSettings] = None) -> int:
    if SESSION_IDLE_TTL_MINUTES != _IMPORT_SESSION_IDLE_TTL_MINUTES:
        return SESSION_IDLE_TTL_MINUTES
    return (settings or load_settings()).wallet_auth_idle_ttl_minutes


def get_session_touch_interval_seconds(settings: Optional[AppSettings] = None) -> int:
    if SESSION_TOUCH_INTERVAL_SECONDS != _IMPORT_SESSION_TOUCH_INTERVAL_SECONDS:
        return SESSION_TOUCH_INTERVAL_SECONDS
    return (settings or load_settings()).wallet_auth_touch_interval_seconds


def get_siws_statement(settings: Optional[AppSettings] = None) -> str:
    if SIWS_STATEMENT != _IMPORT_SIWS_STATEMENT:
        return SIWS_STATEMENT
    return (settings or load_settings()).wallet_auth_statement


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
    statement: Optional[str] = None,
) -> str:
    """Build the canonical legacy SIWS message matching Wallet Standard fields."""
    origin_line = origin.strip().rstrip("/") or "https://noa.local"
    domain = urlsplit(origin_line).netloc or origin_line
    issued = issued_at or _iso(_utc_now())
    statement_text = get_siws_statement() if statement is None else statement
    message = (
        f"{domain} wants you to sign in with your Solana account:\n"
        f"{address}\n\n"
        f"{statement_text}\n\n"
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

    def __init__(
        self,
        storage: Any,
        allowed_origins: Optional[Iterable[str]] = None,
        *,
        settings: Optional[AppSettings] = None,
    ):
        self._s = storage
        self._settings = settings
        configured = allowed_origins or _origins_from_env()
        self._allowed_origins = {_normalise_origin(value) for value in configured if value}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._s.connect() as conn:
            is_postgres = is_postgres_conn(conn)
            skip_ddl = is_postgres and os.getenv("SKIP_RUNTIME_SCHEMA_INIT", "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            if is_postgres and not skip_ddl:
                acquire_write_lock(conn, "schema:init")
            if not skip_ddl:
                ensure_tables(conn, AUTH_TABLES)
                session_columns = table_columns(conn, "wallet_auth_sessions")
                if "last_seen_at" not in session_columns:
                    conn.execute("ALTER TABLE wallet_auth_sessions ADD COLUMN last_seen_at TEXT")
            # 已存在的登录会话在升级后获得一个完整闲置周期，避免部署瞬间批量退出。
            run_sql(
                conn,
                update(wallet_auth_sessions)
                .where(wallet_auth_sessions.c.last_seen_at.is_(None))
                .values(last_seen_at=_iso(_utc_now())),
            )
            # Pre-hardening releases stored bearer tokens in plaintext.  Keeping
            # a lookup fallback would make any historical database copy a live
            # credential source, so invalidate those legacy sessions at startup.
            run_sql(
                conn,
                delete(wallet_auth_sessions).where(
                    wallet_auth_sessions.c.token.not_like("sha256:%")
                ),
            )
            conn.commit()

    def _purge_expired(self) -> None:
        now_dt = _utc_now()
        now = _iso(now_dt)
        idle_cutoff = _iso(
            now_dt - timedelta(minutes=get_session_idle_ttl_minutes(self._settings))
        )
        with self._s.connect() as conn:
            run_sql(
                conn,
                delete(wallet_auth_nonces).where(wallet_auth_nonces.c.expires_at < now),
            )
            run_sql(
                conn,
                delete(wallet_auth_challenges).where(
                    wallet_auth_challenges.c.expires_at < now
                ),
            )
            run_sql(
                conn,
                delete(wallet_auth_sessions).where(
                    (wallet_auth_sessions.c.expires_at < now)
                    | (
                        func.coalesce(
                            wallet_auth_sessions.c.last_seen_at,
                            wallet_auth_sessions.c.created_at,
                        )
                        < idle_cutoff
                    )
                ),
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
        expires = _utc_now() + timedelta(minutes=get_nonce_ttl_minutes(self._settings))
        expiration_time = _iso(expires)
        chain_id = os.getenv("WALLET_AUTH_CHAIN_ID", "solana:mainnet")
        domain = urlsplit(origin_value).netloc
        statement_text = get_siws_statement(self._settings)
        sign_in_input = {
            "domain": domain,
            "address": addr,
            "statement": statement_text,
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
            statement=statement_text,
            chain_id=chain_id,
            issued_at=issued_at,
            expiration_time=expiration_time,
        )
        with self._s.connect() as conn:
            run_sql(
                conn,
                insert(wallet_auth_challenges).values(
                    challenge_id=challenge_id,
                    address=addr,
                    nonce=nonce,
                    message=message,
                    sign_in_input=json.dumps(sign_in_input, ensure_ascii=False),
                    origin=origin_value,
                    expires_at=expiration_time,
                    created_at=issued_at,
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
            cols = (
                wallet_auth_challenges.c.message,
                wallet_auth_challenges.c.origin,
                wallet_auth_challenges.c.expires_at,
            )
            if challenge_id:
                stmt = select(*cols).where(
                    wallet_auth_challenges.c.challenge_id == challenge_id,
                    wallet_auth_challenges.c.address == addr,
                )
            else:
                stmt = (
                    select(*cols)
                    .where(
                        wallet_auth_challenges.c.address == addr,
                        wallet_auth_challenges.c.message == (message or ""),
                    )
                    .order_by(wallet_auth_challenges.c.created_at.desc())
                    .limit(1)
                )
            row = run_sql(conn, stmt).fetchone()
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
                stmt = delete(wallet_auth_challenges).where(
                    wallet_auth_challenges.c.challenge_id == challenge_id,
                    wallet_auth_challenges.c.address == address.strip(),
                )
            else:
                stmt = delete(wallet_auth_challenges).where(
                    wallet_auth_challenges.c.address == address.strip()
                )
            run_sql(conn, stmt)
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
            conditions = [
                wallet_auth_challenges.c.address == addr,
                wallet_auth_challenges.c.message == expected_message,
                wallet_auth_challenges.c.origin == expected_origin,
                wallet_auth_challenges.c.expires_at >= now,
            ]
            if challenge_id:
                conditions.insert(
                    0, wallet_auth_challenges.c.challenge_id == challenge_id
                )
            cursor = run_sql(conn, delete(wallet_auth_challenges).where(*conditions))
            consumed = cursor.rowcount == 1
            conn.commit()
        return consumed

    def create_session(self, user_id: str, address: str) -> Dict[str, str]:
        self._purge_expired()
        token = new_auth_token()
        stored_token = _token_digest(token)
        now = _utc_now()
        expires = now + timedelta(days=get_session_ttl_days(self._settings))
        with self._s.connect() as conn:
            run_sql(
                conn,
                insert(wallet_auth_sessions).values(
                    token=stored_token,
                    user_id=user_id,
                    address=address.strip(),
                    created_at=_iso(now),
                    last_seen_at=_iso(now),
                    expires_at=_iso(expires),
                ),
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
        idle_ttl_minutes = get_session_idle_ttl_minutes(self._settings)
        idle_cutoff = _iso(now_dt - timedelta(minutes=idle_ttl_minutes))
        with self._s.connect() as conn:
            row = run_sql(
                conn,
                select(
                    wallet_auth_sessions.c.token,
                    wallet_auth_sessions.c.user_id,
                    wallet_auth_sessions.c.address,
                    wallet_auth_sessions.c.last_seen_at,
                    wallet_auth_sessions.c.created_at,
                    wallet_auth_sessions.c.expires_at,
                ).where(
                    wallet_auth_sessions.c.token == _token_digest(token.strip()),
                    wallet_auth_sessions.c.expires_at >= now,
                    func.coalesce(
                        wallet_auth_sessions.c.last_seen_at,
                        wallet_auth_sessions.c.created_at,
                    )
                    >= idle_cutoff,
                ),
            ).fetchone()
            if not row:
                return None
            if touch and _should_touch_session(
                row["last_seen_at"] or row["created_at"],
                now_dt,
                idle_ttl_minutes=idle_ttl_minutes,
                touch_interval_seconds=get_session_touch_interval_seconds(
                    self._settings
                ),
            ):
                updated = run_sql(
                    conn,
                    update(wallet_auth_sessions)
                    .where(
                        wallet_auth_sessions.c.token == row["token"],
                        wallet_auth_sessions.c.expires_at >= now,
                        func.coalesce(
                            wallet_auth_sessions.c.last_seen_at,
                            wallet_auth_sessions.c.created_at,
                        )
                        >= idle_cutoff,
                    )
                    .values(last_seen_at=now),
                )
                if updated.rowcount != 1:
                    return None
        return {
            "token": token.strip(), "user_id": row["user_id"],
            "address": row["address"], "expires_at": row["expires_at"],
        }

    def revoke_token(self, token: str) -> None:
        with self._s.connect() as conn:
            run_sql(
                conn,
                delete(wallet_auth_sessions).where(
                    wallet_auth_sessions.c.token == _token_digest(token.strip())
                ),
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


def _should_touch_session(
    last_seen_raw: Optional[str],
    now_dt: datetime,
    *,
    idle_ttl_minutes: Optional[int] = None,
    touch_interval_seconds: Optional[int] = None,
) -> bool:
    """Throttle last_seen_at updates so frequent heartbeats stay read-only."""
    idle_minutes = (
        get_session_idle_ttl_minutes()
        if idle_ttl_minutes is None
        else idle_ttl_minutes
    )
    touch_seconds = (
        get_session_touch_interval_seconds()
        if touch_interval_seconds is None
        else touch_interval_seconds
    )
    max_interval = max(0, idle_minutes * 60 // 4)
    interval_seconds = min(max(0, touch_seconds), max_interval)
    if interval_seconds <= 0 or not last_seen_raw:
        return True
    try:
        last_seen_dt = datetime.fromisoformat(str(last_seen_raw))
    except ValueError:
        return True
    if last_seen_dt.tzinfo is None:
        last_seen_dt = last_seen_dt.replace(tzinfo=timezone.utc)
    return (now_dt - last_seen_dt) >= timedelta(seconds=interval_seconds)
