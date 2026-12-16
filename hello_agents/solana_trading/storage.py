"""Durable swap intent state, bound to authenticated user and wallet."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from hello_agents.infrastructure.database import (
    ConnectionProvider,
    acquire_write_lock,
    db_integrity_errors,
)

from .errors import (
    safe_execution_signature,
    sanitize_execute_result,
    sanitize_order_for_storage,
    stable_intent_error,
)


_TERMINAL_STATES = frozenset({"confirmed", "failed", "expired"})


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class TradeIntentStore:
    def __init__(self, storage: ConnectionProvider, *, ttl_seconds: int = 120) -> None:
        self._storage = storage
        self._ttl_seconds = max(30, min(int(ttl_seconds), 600))
        self._init_schema()

    def _init_schema(self) -> None:
        with self._storage.connect() as conn:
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
                    CREATE TABLE IF NOT EXISTS solana_trade_intents (
                        request_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        wallet_address TEXT NOT NULL,
                        input_mint TEXT NOT NULL,
                        output_mint TEXT NOT NULL,
                        amount TEXT NOT NULL,
                        input_symbol TEXT,
                        output_symbol TEXT,
                        input_decimals INTEGER,
                        output_decimals INTEGER,
                        state TEXT NOT NULL,
                        order_json TEXT NOT NULL,
                        execute_json TEXT,
                        signature TEXT,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        error_code TEXT,
                        error_message TEXT,
                        submitted_at TEXT,
                        confirmed_at TEXT,
                        last_checked_at TEXT,
                        attempt_count INTEGER NOT NULL DEFAULT 0,
                        version INTEGER NOT NULL DEFAULT 1,
                        prepared_message_hash TEXT,
                        signed_message_hash TEXT,
                        wallet_signature TEXT,
                        signed_transaction TEXT,
                        provider_status TEXT,
                        chain_status TEXT,
                        submission_started_at TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_solana_trade_user
                        ON solana_trade_intents(user_id, created_at);
                    CREATE INDEX IF NOT EXISTS idx_solana_trade_signature
                        ON solana_trade_intents(signature);
                    CREATE INDEX IF NOT EXISTS idx_solana_trade_state_expires
                        ON solana_trade_intents(state, expires_at);
                    CREATE TABLE IF NOT EXISTS solana_trade_wallet_halts (
                        wallet_address TEXT PRIMARY KEY,
                        request_id TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(solana_trade_intents)").fetchall()
                }
                migrations = {
                    "error_code": "TEXT",
                    "error_message": "TEXT",
                    "submitted_at": "TEXT",
                    "confirmed_at": "TEXT",
                    "last_checked_at": "TEXT",
                    "attempt_count": "INTEGER NOT NULL DEFAULT 0",
                    "version": "INTEGER NOT NULL DEFAULT 1",
                    "prepared_message_hash": "TEXT",
                    "signed_message_hash": "TEXT",
                    "wallet_signature": "TEXT",
                    "signed_transaction": "TEXT",
                    "provider_status": "TEXT",
                    "chain_status": "TEXT",
                    "submission_started_at": "TEXT",
                    "input_symbol": "TEXT",
                    "output_symbol": "TEXT",
                    "input_decimals": "INTEGER",
                    "output_decimals": "INTEGER",
                    "validation_json": "TEXT",
                }
                for name, definition in migrations.items():
                    if name not in columns:
                        conn.execute(
                            f"ALTER TABLE solana_trade_intents ADD COLUMN {name} {definition}"
                        )
            self._scrub_legacy_provider_payloads(conn)
            self._scrub_terminal_sensitive_material(conn)
            conn.commit()

    @staticmethod
    def _scrub_terminal_sensitive_material(conn: sqlite3.Connection) -> None:
        """Remove replayable wallet material from every terminal intent."""

        placeholders = ", ".join("?" for _ in _TERMINAL_STATES)
        conn.execute(
            f"""
            UPDATE solana_trade_intents
            SET signed_transaction = NULL, wallet_signature = NULL
            WHERE state IN ({placeholders})
              AND (signed_transaction IS NOT NULL OR wallet_signature IS NOT NULL)
            """,
            tuple(sorted(_TERMINAL_STATES)),
        )

    @staticmethod
    def _expire_due_awaiting_signatures(
        conn: Any,
        *,
        now: str,
    ) -> int:
        """Materialize quote expiry and erase any legacy signing material."""

        cursor = conn.execute(
            """
            UPDATE solana_trade_intents
            SET state = 'expired', signed_transaction = NULL, wallet_signature = NULL,
                updated_at = ?, version = version + 1
            WHERE state = 'awaiting_signature' AND expires_at < ?
            """,
            (now, now),
        )
        return int(cursor.rowcount or 0)

    def expire_due_awaiting_signatures(self, *, now: Optional[str] = None) -> int:
        """Public maintenance hook to materialize expired awaiting_signature rows."""
        effective_now = now or _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            count = self._expire_due_awaiting_signatures(conn, now=effective_now)
            conn.commit()
            return count

    @staticmethod
    def _project_intent_expiry(data: Dict[str, Any], *, now: str) -> Dict[str, Any]:
        """Project quote expiry on reads without acquiring a SQLite write lock."""
        if (
            data.get("state") == "awaiting_signature"
            and str(data.get("expires_at") or "") < now
        ):
            data["state"] = "expired"
            data["signed_transaction"] = None
            data["wallet_signature"] = None
        return data

    @staticmethod
    def _scrub_legacy_provider_payloads(conn: Any) -> None:
        """One-time versioned scrub for legacy provider diagnostics; skips clean rows."""

        has_meta_table = (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_meta'"
            ).fetchone()
            is not None
        )
        if has_meta_table:
            done_row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'solana_trade_intents_payload_scrub_v1'"
            ).fetchone()
            if done_row and str(done_row["value"]) == "1":
                return

        rows = conn.execute(
            """
            SELECT request_id, order_json, execute_json, signature, error_code, error_message
            FROM solana_trade_intents
            """
        ).fetchall()
        for row in rows:
            order = sanitize_order_for_storage(_load_json_object(row["order_json"]))
            execute = (
                sanitize_execute_result(_load_json_object(row["execute_json"]))
                if row["execute_json"]
                else None
            )
            error_code = None
            error_message = None
            signature = safe_execution_signature(row["signature"])
            if row["error_code"] or row["error_message"]:
                error_code, error_message = stable_intent_error(row["error_code"])
            new_order_json = json.dumps(order, ensure_ascii=False)
            new_execute_json = (
                json.dumps(execute, ensure_ascii=False) if execute is not None else None
            )
            if (
                new_order_json == row["order_json"]
                and new_execute_json == row["execute_json"]
                and signature == row["signature"]
                and error_code == row["error_code"]
                and error_message == row["error_message"]
            ):
                continue
            conn.execute(
                """
                UPDATE solana_trade_intents
                SET order_json = ?, execute_json = ?, signature = ?,
                    error_code = ?, error_message = ?
                WHERE request_id = ?
                """,
                (
                    new_order_json,
                    new_execute_json,
                    signature,
                    error_code,
                    error_message,
                    row["request_id"],
                ),
            )
        if has_meta_table and rows:
            conn.execute(
                "INSERT INTO app_meta (key, value) "
                "VALUES ('solana_trade_intents_payload_scrub_v1', '1') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            )

    def create(
        self,
        *,
        request_id: str,
        user_id: str,
        wallet_address: str,
        input_mint: str,
        output_mint: str,
        amount: str,
        order: Dict[str, Any],
        input_symbol: str = "",
        output_symbol: str = "",
        input_decimals: Optional[int] = None,
        output_decimals: Optional[int] = None,
        validation: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self._ttl_seconds)
        with self._storage.connect() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO solana_trade_intents (
                        request_id, user_id, wallet_address, input_mint, output_mint,
                        amount, input_symbol, output_symbol, input_decimals, output_decimals,
                        state, order_json, created_at, expires_at, updated_at, validation_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_signature', ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        user_id,
                        wallet_address,
                        input_mint,
                        output_mint,
                        amount,
                        input_symbol or None,
                        output_symbol or None,
                        input_decimals,
                        output_decimals,
                        json.dumps(sanitize_order_for_storage(order), ensure_ascii=False),
                        _iso(now),
                        _iso(expires),
                        _iso(now),
                        json.dumps(validation, ensure_ascii=False) if validation is not None else None,
                    ),
                )
            except db_integrity_errors() as exc:
                raise ValueError("Jupiter request_id 已存在，拒绝覆盖已有交易状态") from exc
            conn.commit()
        return self.get_owned(request_id, user_id, wallet_address) or {}

    def get_owned(self, request_id: str, user_id: str, wallet_address: str) -> Optional[Dict[str, Any]]:
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM solana_trade_intents
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                """,
                (request_id, user_id, wallet_address),
            ).fetchone()
        if not row:
            return None
        data = self._project_intent_expiry(dict(row), now=now)
        data["order"] = sanitize_order_for_storage(_load_json_object(data.pop("order_json")))
        data["validation"] = _load_json_object(data.pop("validation_json", None))
        raw_execute = data.pop("execute_json")
        data["execute"] = sanitize_execute_result(_load_json_object(raw_execute)) if raw_execute else None
        return _sanitize_record_error(data)

    def wallet_halted(self, wallet_address: str) -> bool:
        with self._storage.connect() as conn:
            return conn.execute("SELECT 1 FROM solana_trade_wallet_halts WHERE wallet_address = ?",
                                (wallet_address,)).fetchone() is not None

    def halt_wallet(self, wallet_address: str, request_id: str) -> None:
        with self._storage.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO solana_trade_wallet_halts VALUES (?, ?, ?)",
                         (wallet_address, request_id, _iso(datetime.now(timezone.utc))))
            conn.commit()

    def unhalt_wallet(self, wallet_address: str) -> bool:
        """Explicit operator action to lift a wallet halt after investigation."""
        with self._storage.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM solana_trade_wallet_halts WHERE wallet_address = ?",
                (wallet_address,),
            )
            conn.commit()
        return cursor.rowcount > 0

    def list_halted_wallets(self) -> list[Dict[str, Any]]:
        with self._storage.connect() as conn:
            rows = conn.execute(
                "SELECT wallet_address, request_id, created_at FROM solana_trade_wallet_halts ORDER BY created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def discard_replay_material(self, request_id: str, user_id: str, wallet_address: str) -> None:
        """Keep the public signature for reconciliation, erase expired signed bytes."""
        with self._storage.connect() as conn:
            conn.execute(
                """UPDATE solana_trade_intents SET signed_transaction = NULL, wallet_signature = NULL,
                   updated_at = ?, version = version + 1
                   WHERE request_id = ? AND user_id = ? AND wallet_address = ?""",
                (_iso(datetime.now(timezone.utc)), request_id, user_id, wallet_address),
            )
            conn.commit()

    def list_owned(
        self,
        user_id: str,
        wallet_address: str,
        *,
        limit: int = 20,
    ) -> list[Dict[str, Any]]:
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM solana_trade_intents
                WHERE user_id = ? AND wallet_address = ?
                ORDER BY created_at DESC LIMIT ?
                """,
                (user_id, wallet_address, max(1, min(int(limit), 100))),
            ).fetchall()
        intents: list[Dict[str, Any]] = []
        for row in rows:
            data = self._project_intent_expiry(dict(row), now=now)
            data["order"] = sanitize_order_for_storage(_load_json_object(data.pop("order_json")))
            raw_execute = data.pop("execute_json")
            data["execute"] = sanitize_execute_result(_load_json_object(raw_execute)) if raw_execute else None
            intents.append(_sanitize_record_error(data))
        return intents

    def list_reconcilable(self, *, limit: int = 100) -> list[Dict[str, Any]]:
        """Return pending intents that have canonical signature or exact signed bytes."""
        with self._storage.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM solana_trade_intents
                WHERE state IN ('submitting', 'submitted', 'unknown')
                  AND (
                    (signature IS NOT NULL AND signature != '') OR
                    (signed_transaction IS NOT NULL AND signed_transaction != '')
                  )
                ORDER BY COALESCE(last_checked_at, submitted_at, updated_at) ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 500)),),
            ).fetchall()
        intents: list[Dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            data["order"] = sanitize_order_for_storage(_load_json_object(data.pop("order_json")))
            raw_execute = data.pop("execute_json")
            data["execute"] = sanitize_execute_result(_load_json_object(raw_execute)) if raw_execute else None
            intents.append(_sanitize_record_error(data))
        return intents

    def mark_submitting(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        *,
        signed_transaction: str = "",
        prepared_message_hash: str = "",
        signed_message_hash: str = "",
        wallet_signature: str = "",
        signature_hint: str = "",
    ) -> bool:
        now = datetime.now(timezone.utc)
        with self._storage.connect() as conn:
            self._expire_due_awaiting_signatures(conn, now=_iso(now))
            cur = conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = 'submitting', updated_at = ?, submission_started_at = ?,
                    attempt_count = attempt_count + 1, version = version + 1,
                    signed_transaction = ?, prepared_message_hash = ?,
                    signed_message_hash = ?, wallet_signature = ?,
                    signature = COALESCE(?, signature),
                    error_code = NULL, error_message = NULL
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state = 'awaiting_signature' AND expires_at >= ?
                  AND NOT EXISTS (SELECT 1 FROM solana_trade_wallet_halts h
                                  WHERE h.wallet_address = solana_trade_intents.wallet_address)
                """,
                (
                    _iso(now),
                    _iso(now),
                    signed_transaction or None,
                    prepared_message_hash or None,
                    signed_message_hash or None,
                    wallet_signature or None,
                    signature_hint or None,
                    request_id,
                    user_id,
                    wallet_address,
                    _iso(now),
                ),
            )
            conn.commit()
            return cur.rowcount == 1

    def mark_submission_retry(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        *,
        max_attempts: int = 3,
    ) -> bool:
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            cur = conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = 'submitting', attempt_count = attempt_count + 1,
                    submission_started_at = ?, updated_at = ?, version = version + 1,
                    error_code = NULL, error_message = NULL
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state IN ('submitting', 'unknown')
                  AND signed_transaction IS NOT NULL AND signed_transaction != ''
                  AND attempt_count < ?
                  AND NOT EXISTS (SELECT 1 FROM solana_trade_wallet_halts h
                                  WHERE h.wallet_address = solana_trade_intents.wallet_address)
                """,
                (now, now, request_id, user_id, wallet_address, max_attempts),
            )
            if cur.rowcount == 0:
                # Exhausting the replay budget says nothing about chain outcome.
                error_code, error_message = stable_intent_error("execute_transport_error")
                conn.execute(
                    """
                    UPDATE solana_trade_intents
                    SET state = 'unknown', signed_transaction = NULL, wallet_signature = NULL,
                        error_code = ?, error_message = ?, last_checked_at = ?,
                        updated_at = ?, version = version + 1
                    WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                      AND state IN ('submitting', 'unknown')
                      AND attempt_count >= ?
                    """,
                    (
                        error_code,
                        error_message,
                        now,
                        now,
                        request_id,
                        user_id,
                        wallet_address,
                        max_attempts,
                    ),
                )
            conn.commit()
            return cur.rowcount == 1

    def mark_executing(self, request_id: str, user_id: str, wallet_address: str) -> bool:
        """Compatibility alias for callers deployed before the submitting state."""

        return self.mark_submitting(request_id, user_id, wallet_address)

    def mark_unknown(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        *,
        error_code: str = "execute_transport_error",
        error_message: str = "无法确认交易是否已广播",
    ) -> None:
        error_code, error_message = stable_intent_error(
            error_code,
            default_code="execute_transport_error",
        )
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = 'unknown', error_code = ?, error_message = ?,
                    last_checked_at = ?, updated_at = ?, version = version + 1
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state IN ('executing', 'submitting', 'submitted', 'unknown')
                """,
                (
                    error_code,
                    error_message,
                    now,
                    now,
                    request_id,
                    user_id,
                    wallet_address,
                ),
            )
            conn.commit()

    def mark_expired_unlanded(self, request_id: str, user_id: str, wallet_address: str, *, signature: str) -> bool:
        """Only called after finalized expiry AND a fresh negative history lookup."""
        code, message = stable_intent_error("transaction_expired")
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            cur = conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = 'expired', chain_status = 'expired_unlanded',
                    error_code = ?, error_message = ?, last_checked_at = ?, updated_at = ?,
                    signed_transaction = NULL, wallet_signature = NULL, version = version + 1
                WHERE request_id = ? AND user_id = ? AND wallet_address = ? AND signature = ?
                  AND state IN ('executing', 'submitting', 'submitted', 'unknown')
                """,
                (code, message, now, now, request_id, user_id, wallet_address, signature),
            )
            conn.commit()
            return cur.rowcount == 1

    def get_confirmed_by_signature(self, signature: str, user_id: str) -> Optional[Dict[str, Any]]:
        if not signature:
            return None
        with self._storage.connect() as conn:
            row = conn.execute(
                """
                SELECT request_id, user_id, wallet_address, input_mint, output_mint,
                       amount, input_symbol, output_symbol, input_decimals, output_decimals,
                       state, signature, execute_json, created_at, updated_at
                FROM solana_trade_intents
                WHERE signature = ? AND user_id = ? AND state = 'confirmed'
                """,
                (signature, user_id),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        raw_execute = data.pop("execute_json")
        data["execute"] = sanitize_execute_result(_load_json_object(raw_execute)) if raw_execute else None
        return _sanitize_record_error(data)

    def finish(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        result: Dict[str, Any],
        *,
        chain_failure: bool = False,
    ) -> Dict[str, Any]:
        safe_result = sanitize_execute_result(result)
        provider_status = safe_result.get("status")
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            # Read and update under one write lock: neither a concurrent receipt
            # nor an incomplete provider response may replace transaction identity.
            acquire_write_lock(conn, f"trade_intent:{request_id}")
            row = conn.execute(
                "SELECT signature, state FROM solana_trade_intents "
                "WHERE request_id = ? AND user_id = ? AND wallet_address = ?",
                (request_id, user_id, wallet_address),
            ).fetchone()
            known_signature = row["signature"] if row else None
            returned_signature = safe_result.get("signature")
            mismatch = bool(known_signature and returned_signature and known_signature != returned_signature)
            signature = known_signature or returned_signature
            error_code = error_message = None
            if chain_failure and not mismatch:
                state = "failed"
                error_code, error_message = stable_intent_error("chain_execution_failed")
            elif mismatch or provider_status in {"Failed", "Unknown"}:
                state = "unknown"
                error_code, error_message = stable_intent_error("execute_transport_error")
                safe_result = {"status": "Unknown"}
            else:
                # Provider acceptance is not canonical chain confirmation.
                state = "submitted" if signature else "unknown"
            if signature:
                safe_result["signature"] = signature
            if error_code:
                safe_result.update(errorCode=error_code, error=error_message)
            discard_material = state == "failed" or mismatch
            has_signature = bool(signature)
            conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = ?, execute_json = ?, signature = ?,
                    error_code = ?, error_message = ?,
                    signed_transaction = CASE WHEN ? THEN NULL ELSE signed_transaction END,
                    wallet_signature = CASE WHEN ? THEN NULL ELSE wallet_signature END,
                    submitted_at = CASE WHEN ? THEN COALESCE(submitted_at, ?) ELSE submitted_at END,
                    provider_status = ?, last_checked_at = ?, updated_at = ?, version = version + 1
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state IN ('executing', 'submitting', 'submitted', 'unknown')
                """,
                (
                    state,
                    json.dumps(safe_result, ensure_ascii=False),
                    signature,
                    error_code,
                    error_message,
                    discard_material,
                    discard_material,
                    has_signature,
                    now,
                    provider_status,
                    now,
                    now,
                    request_id,
                    user_id,
                    wallet_address,
                ),
            )
            conn.commit()
        return safe_result

    def mark_confirmed(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        *,
        signature: str,
        confirmation_status: str,
        result: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Move a submitted intent to confirmed only from canonical RPC evidence."""

        now = _iso(datetime.now(timezone.utc))
        safe_result = None
        if result:
            safe_result = sanitize_execute_result(
                {**result, "status": "Success", "signature": signature}
            )
        safe_signature = safe_execution_signature(signature)
        if not safe_signature:
            return False
        safe_chain_status = (
            confirmation_status
            if confirmation_status in {"confirmed", "finalized"}
            else "confirmed"
        )
        with self._storage.connect() as conn:
            cur = conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = 'confirmed', signature = ?, chain_status = ?,
                    execute_json = COALESCE(?, execute_json),
                    confirmed_at = ?, last_checked_at = ?, updated_at = ?,
                    error_code = NULL, error_message = NULL,
                    signed_transaction = NULL, wallet_signature = NULL,
                    version = version + 1
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state IN ('executing', 'submitting', 'submitted', 'unknown')
                  AND (signature IS NULL OR signature = ?)
                """,
                (
                    safe_signature,
                    safe_chain_status,
                    json.dumps(safe_result, ensure_ascii=False) if safe_result else None,
                    now,
                    now,
                    now,
                    request_id,
                    user_id,
                    wallet_address,
                    safe_signature,
                ),
            )
            conn.commit()
            return cur.rowcount == 1


def _load_json_object(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _sanitize_record_error(data: Dict[str, Any]) -> Dict[str, Any]:
    data["signature"] = safe_execution_signature(data.get("signature"))
    if data.get("error_code") or data.get("error_message"):
        data["error_code"], data["error_message"] = stable_intent_error(
            data.get("error_code")
        )
    return data
