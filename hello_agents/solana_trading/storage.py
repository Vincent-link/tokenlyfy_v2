"""Durable swap intent state, bound to authenticated user and wallet."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from sqlalchemy import (
    and_,
    delete,
    exists,
    func,
    insert,
    literal,
    or_,
    select,
    update,
)
from hello_agents.infrastructure.database import (
    ConnectionProvider,
    acquire_write_lock,
    db_integrity_errors,
    dialect_insert,
    ensure_tables,
    is_postgres_conn,
    run_sql,
    table_columns,
    table_exists,
)
from hello_agents.infrastructure.tables import (
    SOLANA_TRADE_TABLES,
    app_meta,
    solana_trade_intents,
    solana_trade_wallet_halts,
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
    def __init__(
        self,
        storage: ConnectionProvider,
        *,
        ttl_seconds: int = 120,
        submitting_lease_seconds: Optional[float] = None,
        run_startup_scrub: bool = True,
    ) -> None:
        self._storage = storage
        self._ttl_seconds = max(30, min(int(ttl_seconds), 600))
        if submitting_lease_seconds is None:
            try:
                jupiter_timeout = max(1.0, float(os.getenv("JUPITER_TIMEOUT_SECONDS", "15") or "15"))
            except ValueError:
                jupiter_timeout = 15.0
            submitting_lease_seconds = max(20.0, jupiter_timeout + 5.0)
        self._submitting_lease_seconds = max(1.0, float(submitting_lease_seconds))
        self._run_startup_scrub = bool(run_startup_scrub)
        self._init_schema()

    def _lease_cutoff_iso(self) -> str:
        return _iso(
            datetime.now(timezone.utc) - timedelta(seconds=self._submitting_lease_seconds)
        )

    def _init_schema(self) -> None:
        with self._storage.connect() as conn:
            is_postgres = is_postgres_conn(conn)
            skip_ddl = is_postgres and os.getenv("SKIP_RUNTIME_SCHEMA_INIT", "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            if is_postgres and not skip_ddl:
                acquire_write_lock(conn, "schema:init")
            if not skip_ddl:
                ensure_tables(conn, SOLANA_TRADE_TABLES)
                columns = table_columns(conn, "solana_trade_intents")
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
            if self._run_startup_scrub:
                self._scrub_legacy_provider_payloads(conn)
                self._scrub_terminal_sensitive_material(conn)
            conn.commit()

    def run_maintenance_scrub(self) -> None:
        """Run one-time legacy payload scrub and terminal sensitive-material scrub."""
        with self._storage.connect() as conn:
            self._scrub_legacy_provider_payloads(conn)
            self._scrub_terminal_sensitive_material(conn)
            conn.commit()

    @staticmethod
    def _scrub_terminal_sensitive_material(conn: Any) -> None:
        """Remove replayable wallet material from every terminal intent."""

        run_sql(
            conn,
            update(solana_trade_intents)
            .where(
                solana_trade_intents.c.state.in_(sorted(_TERMINAL_STATES)),
                or_(
                    solana_trade_intents.c.signed_transaction.is_not(None),
                    solana_trade_intents.c.wallet_signature.is_not(None),
                ),
            )
            .values(signed_transaction=None, wallet_signature=None),
        )

    @staticmethod
    def _expire_due_awaiting_signatures(
        conn: Any,
        *,
        now: str,
    ) -> int:
        """Materialize quote expiry and erase any legacy signing material."""

        cursor = run_sql(
            conn,
            update(solana_trade_intents)
            .where(
                solana_trade_intents.c.state == "awaiting_signature",
                solana_trade_intents.c.expires_at < now,
            )
            .values(
                state="expired",
                signed_transaction=None,
                wallet_signature=None,
                updated_at=now,
                version=solana_trade_intents.c.version + 1,
            ),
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

        has_meta_table = table_exists(conn, "app_meta")
        if has_meta_table:
            done_row = run_sql(
                conn,
                select(app_meta.c.value).where(
                    app_meta.c.key == "solana_trade_intents_payload_scrub_v1"
                ),
            ).fetchone()
            if done_row and str(done_row["value"]) == "1":
                return

        rows = run_sql(
            conn,
            select(
                solana_trade_intents.c.request_id,
                solana_trade_intents.c.order_json,
                solana_trade_intents.c.execute_json,
                solana_trade_intents.c.signature,
                solana_trade_intents.c.error_code,
                solana_trade_intents.c.error_message,
            ),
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
            run_sql(
                conn,
                update(solana_trade_intents)
                .where(solana_trade_intents.c.request_id == row["request_id"])
                .values(
                    order_json=new_order_json,
                    execute_json=new_execute_json,
                    signature=signature,
                    error_code=error_code,
                    error_message=error_message,
                ),
            )
        if has_meta_table and rows:
            meta_stmt = dialect_insert(conn, app_meta).values(
                key="solana_trade_intents_payload_scrub_v1",
                value="1",
            )
            meta_stmt = meta_stmt.on_conflict_do_update(
                index_elements=[app_meta.c.key],
                set_={"value": meta_stmt.excluded.value},
            )
            run_sql(conn, meta_stmt)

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
                run_sql(
                    conn,
                    insert(solana_trade_intents).values(
                        request_id=request_id,
                        user_id=user_id,
                        wallet_address=wallet_address,
                        input_mint=input_mint,
                        output_mint=output_mint,
                        amount=amount,
                        input_symbol=input_symbol or None,
                        output_symbol=output_symbol or None,
                        input_decimals=input_decimals,
                        output_decimals=output_decimals,
                        state="awaiting_signature",
                        order_json=json.dumps(
                            sanitize_order_for_storage(order), ensure_ascii=False
                        ),
                        created_at=_iso(now),
                        expires_at=_iso(expires),
                        updated_at=_iso(now),
                        validation_json=json.dumps(validation, ensure_ascii=False)
                        if validation is not None
                        else None,
                    ),
                )
            except db_integrity_errors() as exc:
                raise ValueError("Jupiter request_id 已存在，拒绝覆盖已有交易状态") from exc
            conn.commit()
        return self.get_owned(request_id, user_id, wallet_address) or {}

    def get_owned(self, request_id: str, user_id: str, wallet_address: str) -> Optional[Dict[str, Any]]:
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            row = run_sql(
                conn,
                select(solana_trade_intents).where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                ),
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
            return (
                run_sql(
                    conn,
                    select(literal(1))
                    .select_from(solana_trade_wallet_halts)
                    .where(
                        solana_trade_wallet_halts.c.wallet_address == wallet_address
                    ),
                ).fetchone()
                is not None
            )

    def halt_wallet(self, wallet_address: str, request_id: str) -> None:
        with self._storage.connect() as conn:
            stmt = (
                dialect_insert(conn, solana_trade_wallet_halts)
                .values(
                    wallet_address=wallet_address,
                    request_id=request_id,
                    created_at=_iso(datetime.now(timezone.utc)),
                )
                .on_conflict_do_nothing()
            )
            run_sql(conn, stmt)
            conn.commit()

    def unhalt_wallet(self, wallet_address: str) -> bool:
        """Explicit operator action to lift a wallet halt after investigation."""
        with self._storage.connect() as conn:
            cursor = run_sql(
                conn,
                delete(solana_trade_wallet_halts).where(
                    solana_trade_wallet_halts.c.wallet_address == wallet_address
                ),
            )
            conn.commit()
        return cursor.rowcount > 0

    def list_halted_wallets(self) -> list[Dict[str, Any]]:
        with self._storage.connect() as conn:
            rows = run_sql(
                conn,
                select(
                    solana_trade_wallet_halts.c.wallet_address,
                    solana_trade_wallet_halts.c.request_id,
                    solana_trade_wallet_halts.c.created_at,
                ).order_by(solana_trade_wallet_halts.c.created_at.desc()),
            ).fetchall()
        return [dict(row) for row in rows]

    def discard_replay_material(self, request_id: str, user_id: str, wallet_address: str) -> None:
        """Keep the public signature for reconciliation, erase expired signed bytes."""
        with self._storage.connect() as conn:
            run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                )
                .values(
                    signed_transaction=None,
                    wallet_signature=None,
                    updated_at=_iso(datetime.now(timezone.utc)),
                    version=solana_trade_intents.c.version + 1,
                ),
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
            rows = run_sql(
                conn,
                select(solana_trade_intents)
                .where(
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                )
                .order_by(solana_trade_intents.c.created_at.desc())
                .limit(max(1, min(int(limit), 100))),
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
        lease_cutoff = self._lease_cutoff_iso()
        with self._storage.connect() as conn:
            rows = run_sql(
                conn,
                select(solana_trade_intents)
                .where(
                    or_(
                        solana_trade_intents.c.state.in_(("submitted", "unknown")),
                        and_(
                            solana_trade_intents.c.state == "submitting",
                            func.coalesce(
                                solana_trade_intents.c.submission_started_at,
                                solana_trade_intents.c.updated_at,
                            )
                            <= lease_cutoff,
                        ),
                    ),
                    or_(
                        and_(
                            solana_trade_intents.c.signature.is_not(None),
                            solana_trade_intents.c.signature != "",
                        ),
                        and_(
                            solana_trade_intents.c.signed_transaction.is_not(None),
                            solana_trade_intents.c.signed_transaction != "",
                        ),
                    ),
                )
                .order_by(
                    func.coalesce(
                        solana_trade_intents.c.last_checked_at,
                        solana_trade_intents.c.submitted_at,
                        solana_trade_intents.c.updated_at,
                    ).asc()
                )
                .limit(max(1, min(int(limit), 500))),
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
        now_iso = _iso(now)
        values: Dict[str, Any] = {
            "state": "submitting",
            "updated_at": now_iso,
            "submission_started_at": now_iso,
            "attempt_count": solana_trade_intents.c.attempt_count + 1,
            "version": solana_trade_intents.c.version + 1,
            "signed_transaction": signed_transaction or None,
            "prepared_message_hash": prepared_message_hash or None,
            "signed_message_hash": signed_message_hash or None,
            "wallet_signature": wallet_signature or None,
            "error_code": None,
            "error_message": None,
        }
        if signature_hint:
            values["signature"] = func.coalesce(
                literal(signature_hint), solana_trade_intents.c.signature
            )
        not_halted = ~exists(
            select(literal(1)).where(
                solana_trade_wallet_halts.c.wallet_address
                == solana_trade_intents.c.wallet_address
            )
        )
        with self._storage.connect() as conn:
            self._expire_due_awaiting_signatures(conn, now=now_iso)
            cur = run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    solana_trade_intents.c.state == "awaiting_signature",
                    solana_trade_intents.c.expires_at >= now_iso,
                    not_halted,
                )
                .values(**values),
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
        lease_cutoff = self._lease_cutoff_iso()
        recoverable_state = or_(
            solana_trade_intents.c.state == "unknown",
            and_(
                solana_trade_intents.c.state == "submitting",
                func.coalesce(
                    solana_trade_intents.c.submission_started_at,
                    solana_trade_intents.c.updated_at,
                )
                <= lease_cutoff,
            ),
        )
        not_halted = ~exists(
            select(literal(1)).where(
                solana_trade_wallet_halts.c.wallet_address
                == solana_trade_intents.c.wallet_address
            )
        )
        with self._storage.connect() as conn:
            cur = run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    recoverable_state,
                    solana_trade_intents.c.signed_transaction.is_not(None),
                    solana_trade_intents.c.signed_transaction != "",
                    solana_trade_intents.c.attempt_count < max_attempts,
                    not_halted,
                )
                .values(
                    state="submitting",
                    attempt_count=solana_trade_intents.c.attempt_count + 1,
                    submission_started_at=now,
                    updated_at=now,
                    version=solana_trade_intents.c.version + 1,
                    error_code=None,
                    error_message=None,
                ),
            )
            if cur.rowcount == 0:
                # Exhausting the replay budget says nothing about chain outcome.
                # Never scrub material for an actively leased 'submitting' intent.
                error_code, error_message = stable_intent_error("execute_transport_error")
                run_sql(
                    conn,
                    update(solana_trade_intents)
                    .where(
                        solana_trade_intents.c.request_id == request_id,
                        solana_trade_intents.c.user_id == user_id,
                        solana_trade_intents.c.wallet_address == wallet_address,
                        recoverable_state,
                        solana_trade_intents.c.attempt_count >= max_attempts,
                    )
                    .values(
                        state="unknown",
                        signed_transaction=None,
                        wallet_signature=None,
                        error_code=error_code,
                        error_message=error_message,
                        last_checked_at=now,
                        updated_at=now,
                        version=solana_trade_intents.c.version + 1,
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
        respect_lease: bool = False,
    ) -> None:
        error_code, error_message = stable_intent_error(
            error_code,
            default_code="execute_transport_error",
        )
        now = _iso(datetime.now(timezone.utc))
        lease_cutoff = self._lease_cutoff_iso()
        with self._storage.connect() as conn:
            if respect_lease:
                state_cond = or_(
                    solana_trade_intents.c.state.in_(
                        ("executing", "submitted", "unknown")
                    ),
                    and_(
                        solana_trade_intents.c.state == "submitting",
                        func.coalesce(
                            solana_trade_intents.c.submission_started_at,
                            solana_trade_intents.c.updated_at,
                        )
                        <= lease_cutoff,
                    ),
                )
            else:
                state_cond = solana_trade_intents.c.state.in_(
                    ("executing", "submitting", "submitted", "unknown")
                )
            run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    state_cond,
                )
                .values(
                    state="unknown",
                    error_code=error_code,
                    error_message=error_message,
                    last_checked_at=now,
                    updated_at=now,
                    version=solana_trade_intents.c.version + 1,
                ),
            )
            conn.commit()

    def mark_expired_unlanded(self, request_id: str, user_id: str, wallet_address: str, *, signature: str) -> bool:
        """Only called after finalized expiry AND a fresh negative history lookup."""
        code, message = stable_intent_error("transaction_expired")
        now = _iso(datetime.now(timezone.utc))
        with self._storage.connect() as conn:
            cur = run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    solana_trade_intents.c.signature == signature,
                    solana_trade_intents.c.state.in_(
                        ("executing", "submitting", "submitted", "unknown")
                    ),
                )
                .values(
                    state="expired",
                    chain_status="expired_unlanded",
                    error_code=code,
                    error_message=message,
                    last_checked_at=now,
                    updated_at=now,
                    signed_transaction=None,
                    wallet_signature=None,
                    version=solana_trade_intents.c.version + 1,
                ),
            )
            conn.commit()
            return cur.rowcount == 1

    def get_confirmed_by_signature(self, signature: str, user_id: str) -> Optional[Dict[str, Any]]:
        if not signature:
            return None
        with self._storage.connect() as conn:
            row = run_sql(
                conn,
                select(
                    solana_trade_intents.c.request_id,
                    solana_trade_intents.c.user_id,
                    solana_trade_intents.c.wallet_address,
                    solana_trade_intents.c.input_mint,
                    solana_trade_intents.c.output_mint,
                    solana_trade_intents.c.amount,
                    solana_trade_intents.c.input_symbol,
                    solana_trade_intents.c.output_symbol,
                    solana_trade_intents.c.input_decimals,
                    solana_trade_intents.c.output_decimals,
                    solana_trade_intents.c.state,
                    solana_trade_intents.c.signature,
                    solana_trade_intents.c.execute_json,
                    solana_trade_intents.c.created_at,
                    solana_trade_intents.c.updated_at,
                ).where(
                    solana_trade_intents.c.signature == signature,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.state == "confirmed",
                ),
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
            row = run_sql(
                conn,
                select(
                    solana_trade_intents.c.signature,
                    solana_trade_intents.c.state,
                ).where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                ),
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
            update_values: Dict[str, Any] = {
                "state": state,
                "execute_json": json.dumps(safe_result, ensure_ascii=False),
                "signature": signature,
                "error_code": error_code,
                "error_message": error_message,
                "provider_status": provider_status,
                "last_checked_at": now,
                "updated_at": now,
                "version": solana_trade_intents.c.version + 1,
            }
            if discard_material:
                update_values["signed_transaction"] = None
                update_values["wallet_signature"] = None
            if has_signature:
                update_values["submitted_at"] = func.coalesce(
                    solana_trade_intents.c.submitted_at, now
                )
            run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    solana_trade_intents.c.state.in_(
                        ("executing", "submitting", "submitted", "unknown")
                    ),
                )
                .values(**update_values),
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
        confirm_values: Dict[str, Any] = {
            "state": "confirmed",
            "signature": safe_signature,
            "chain_status": safe_chain_status,
            "confirmed_at": now,
            "last_checked_at": now,
            "updated_at": now,
            "error_code": None,
            "error_message": None,
            "signed_transaction": None,
            "wallet_signature": None,
            "version": solana_trade_intents.c.version + 1,
        }
        if safe_result:
            confirm_values["execute_json"] = json.dumps(
                safe_result, ensure_ascii=False
            )
        with self._storage.connect() as conn:
            cur = run_sql(
                conn,
                update(solana_trade_intents)
                .where(
                    solana_trade_intents.c.request_id == request_id,
                    solana_trade_intents.c.user_id == user_id,
                    solana_trade_intents.c.wallet_address == wallet_address,
                    solana_trade_intents.c.state.in_(
                        ("executing", "submitting", "submitted", "unknown")
                    ),
                    or_(
                        solana_trade_intents.c.signature.is_(None),
                        solana_trade_intents.c.signature == safe_signature,
                    ),
                )
                .values(**confirm_values),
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
