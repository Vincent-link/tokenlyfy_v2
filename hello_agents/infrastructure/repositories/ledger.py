"""Ledger persistence."""

from __future__ import annotations
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Sequence
from sqlalchemy import bindparam, case, delete, func, literal_column, select
from hello_agents.infrastructure.database import (
    Repository,
    dialect_insert,
    is_postgres_conn,
    table_exists,
)
from hello_agents.infrastructure.tables import (
    historical_sol_prices,
    portfolio_cost_checkpoints,
    solana_trade_intents,
    trade_attributions,
    wallet_activity_ledger,
    wallet_activity_sync,
    wallet_cost_basis,
)
from .common import _utc_now_iso

logger = logging.getLogger(__name__)


class LedgerRepository(Repository):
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
        with self.connect() as conn:
            stmt = dialect_insert(conn, trade_attributions).values(
                chain=chain,
                signature=sig,
                user_id=uid,
                wallet_address=wallet,
                source=source,
                session_id=session_id,
                request_id=request_id,
                input_mint=input_mint,
                output_mint=output_mint,
                input_symbol=input_symbol,
                output_symbol=output_symbol,
                input_amount=input_amount,
                created_at=now,
                updated_at=now,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    trade_attributions.c.chain,
                    trade_attributions.c.signature,
                ],
                set_={
                    "user_id": stmt.excluded.user_id,
                    "wallet_address": stmt.excluded.wallet_address,
                    "source": stmt.excluded.source,
                    "session_id": func.coalesce(
                        stmt.excluded.session_id, trade_attributions.c.session_id
                    ),
                    "request_id": func.coalesce(
                        stmt.excluded.request_id, trade_attributions.c.request_id
                    ),
                    "input_mint": func.coalesce(
                        stmt.excluded.input_mint, trade_attributions.c.input_mint
                    ),
                    "output_mint": func.coalesce(
                        stmt.excluded.output_mint, trade_attributions.c.output_mint
                    ),
                    "input_symbol": func.coalesce(
                        stmt.excluded.input_symbol, trade_attributions.c.input_symbol
                    ),
                    "output_symbol": func.coalesce(
                        stmt.excluded.output_symbol, trade_attributions.c.output_symbol
                    ),
                    "input_amount": func.coalesce(
                        stmt.excluded.input_amount, trade_attributions.c.input_amount
                    ),
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            conn.execute(stmt)
            self.delete_portfolio_checkpoint(
                user_id=uid,
                wallet_address=wallet,
                chain=chain,
                conn=conn,
            )
            conn.commit()

    def get_trade_attributions(
        self,
        user_id: str,
        signatures: List[str],
        *,
        chain: str = "solana",
    ) -> Dict[str, Dict[str, Any]]:
        clean = list(
            dict.fromkeys(
                str(sig or "").strip() for sig in signatures if str(sig or "").strip()
            )
        )
        if not clean:
            return {}
        rows: List[Any] = []
        with self.connect() as conn:
            for start in range(0, len(clean), 500):
                chunk = clean[start : start + 500]
                stmt = select(trade_attributions).where(
                    trade_attributions.c.chain == chain,
                    trade_attributions.c.user_id == user_id,
                    trade_attributions.c.signature.in_(chunk),
                )
                rows.extend(conn.execute(stmt).fetchall())
        return {str(row["signature"]): dict(row) for row in rows}

    def get_historical_sol_prices(
        self, timestamps: Sequence[int]
    ) -> Dict[int, Dict[str, Any]]:
        if not timestamps:
            return {}
        result: Dict[int, Dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(timestamps), 500):
                chunk = list(timestamps[start : start + 500])
                stmt = select(historical_sol_prices).where(
                    historical_sol_prices.c.requested_at.in_(chunk)
                )
                rows = conn.execute(stmt).fetchall()
                for row in rows:
                    result[row["requested_at"]] = {
                        "evidence": json.loads(row["evidence_json"])
                        if row["evidence_json"]
                        else None,
                        "checked_at": row["checked_at"],
                    }
        return result

    def save_historical_sol_prices(
        self, prices: Dict[int, Any], checked_at: int
    ) -> None:
        if not prices:
            return
        rows = [
            {
                "requested_at": timestamp,
                "evidence_json": json.dumps(evidence) if evidence else None,
                "checked_at": checked_at,
            }
            for timestamp, evidence in prices.items()
        ]
        with self.connect() as conn:
            stmt = dialect_insert(conn, historical_sol_prices).values(
                requested_at=bindparam("requested_at"),
                evidence_json=bindparam("evidence_json"),
                checked_at=bindparam("checked_at"),
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[historical_sol_prices.c.requested_at],
                set_={
                    "evidence_json": stmt.excluded.evidence_json,
                    "checked_at": stmt.excluded.checked_at,
                },
            )
            conn.executemany(stmt, rows)
            conn.commit()

    def list_wallet_cost_basis(
        self, user_id: str, wallet_address: str
    ) -> List[Dict[str, Any]]:
        stmt = select(
            wallet_cost_basis.c.signature,
            wallet_cost_basis.c.mint,
            wallet_cost_basis.c.cost_usd,
            wallet_cost_basis.c.note,
            wallet_cost_basis.c.updated_at,
        ).where(
            wallet_cost_basis.c.user_id == user_id,
            wallet_cost_basis.c.wallet_address == wallet_address,
        )
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(stmt).fetchall()]

    def save_wallet_cost_basis(
        self,
        user_id: str,
        wallet_address: str,
        signature: str,
        mint: str,
        cost_usd: str | None,
        note: str = "",
    ) -> None:
        with self.connect() as conn:
            if cost_usd is None:
                stmt = delete(wallet_cost_basis).where(
                    wallet_cost_basis.c.user_id == user_id,
                    wallet_cost_basis.c.wallet_address == wallet_address,
                    wallet_cost_basis.c.signature == signature,
                    wallet_cost_basis.c.mint == mint,
                )
                conn.execute(stmt)
            else:
                stmt = dialect_insert(conn, wallet_cost_basis).values(
                    user_id=user_id,
                    wallet_address=wallet_address,
                    signature=signature,
                    mint=mint,
                    cost_usd=cost_usd,
                    note=note,
                    updated_at=_utc_now_iso(),
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[
                        wallet_cost_basis.c.user_id,
                        wallet_cost_basis.c.wallet_address,
                        wallet_cost_basis.c.signature,
                        wallet_cost_basis.c.mint,
                    ],
                    set_={
                        "cost_usd": stmt.excluded.cost_usd,
                        "note": stmt.excluded.note,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
                conn.execute(stmt)
            self.delete_portfolio_checkpoint(
                user_id=user_id,
                wallet_address=wallet_address,
                chain=None,
                conn=conn,
            )
            conn.commit()

    def upsert_wallet_activities(
        self,
        *,
        user_id: str,
        wallet_address: str,
        activities: Sequence[Dict[str, Any]],
        chain: str = "solana",
    ) -> int:
        now = _utc_now_iso()
        written = 0
        with self.connect() as conn:
            is_postgres = is_postgres_conn(conn)
            for activity in activities:
                signature = str(
                    activity.get("signature") or activity.get("id") or ""
                ).strip()
                if not signature:
                    continue
                deltas = activity.get("asset_deltas")
                # Parsed failed/fee-only transactions may have no asset delta.
                # Their payer/fee evidence must survive signature-only refreshes.
                parsed_fee_evidence = (
                    type(activity.get("fee_evidence_version")) is int
                    and activity["fee_evidence_version"] >= 1
                )
                enrichment = (
                    "enriched"
                    if parsed_fee_evidence or isinstance(deltas, list) and bool(deltas)
                    else "signature_only"
                )
                block_time = activity.get("block_time")
                try:
                    normalized_block_time = (
                        int(block_time) if block_time is not None else None
                    )
                except (TypeError, ValueError):
                    normalized_block_time = None
                stmt = dialect_insert(conn, wallet_activity_ledger).values(
                    chain=chain,
                    signature=signature,
                    user_id=user_id,
                    wallet_address=wallet_address,
                    block_time=normalized_block_time,
                    activity_json=json.dumps(activity, ensure_ascii=False),
                    enrichment_status=enrichment,
                    created_at=now,
                    updated_at=now,
                )
                if is_postgres:
                    existing_fee_ver: Any = literal_column(
                        "CASE WHEN (CAST(wallet_activity_ledger.activity_json AS JSONB)->>'fee_evidence_version') ~ '^[0-9]+$' "
                        "THEN (CAST(wallet_activity_ledger.activity_json AS JSONB)->>'fee_evidence_version')::INTEGER ELSE 0 END"
                    )
                    incoming_fee_ver: Any = literal_column(
                        "CASE WHEN (CAST(excluded.activity_json AS JSONB)->>'fee_evidence_version') ~ '^[0-9]+$' "
                        "THEN (CAST(excluded.activity_json AS JSONB)->>'fee_evidence_version')::INTEGER ELSE 0 END"
                    )
                else:
                    existing_fee_ver = func.coalesce(
                        func.json_extract(
                            wallet_activity_ledger.c.activity_json,
                            "$.fee_evidence_version",
                        ),
                        0,
                    )
                    incoming_fee_ver = func.coalesce(
                        func.json_extract(
                            stmt.excluded.activity_json,
                            "$.fee_evidence_version",
                        ),
                        0,
                    )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[
                        wallet_activity_ledger.c.chain,
                        wallet_activity_ledger.c.signature,
                        wallet_activity_ledger.c.wallet_address,
                    ],
                    set_={
                        "user_id": stmt.excluded.user_id,
                        "block_time": func.coalesce(
                            stmt.excluded.block_time,
                            wallet_activity_ledger.c.block_time,
                        ),
                        "activity_json": case(
                            (
                                (
                                    wallet_activity_ledger.c.enrichment_status
                                    == "enriched"
                                )
                                & (stmt.excluded.enrichment_status == "signature_only"),
                                wallet_activity_ledger.c.activity_json,
                            ),
                            (
                                existing_fee_ver > incoming_fee_ver,
                                wallet_activity_ledger.c.activity_json,
                            ),
                            else_=stmt.excluded.activity_json,
                        ),
                        "enrichment_status": case(
                            (
                                wallet_activity_ledger.c.enrichment_status == "enriched",
                                "enriched",
                            ),
                            else_=stmt.excluded.enrichment_status,
                        ),
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
                conn.execute(stmt)
                written += 1
            if written > 0:
                self.delete_portfolio_checkpoint(
                    user_id=user_id,
                    wallet_address=wallet_address,
                    chain=chain,
                    conn=conn,
                )
            conn.commit()
        return written

    def list_wallet_activities(
        self,
        *,
        user_id: str,
        wallet_address: str,
        limit: Optional[int] = 50,
        offset: int = 0,
        chain: str = "solana",
    ) -> List[Dict[str, Any]]:
        stmt = (
            select(wallet_activity_ledger.c.activity_json)
            .where(
                wallet_activity_ledger.c.chain == chain,
                wallet_activity_ledger.c.user_id == user_id,
                wallet_activity_ledger.c.wallet_address == wallet_address,
            )
            .order_by(
                func.coalesce(wallet_activity_ledger.c.block_time, 0).desc(),
                wallet_activity_ledger.c.created_at.desc(),
            )
        )
        if limit is not None:
            stmt = stmt.limit(max(1, min(int(limit), 500))).offset(max(0, int(offset)))
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        activities: List[Dict[str, Any]] = []
        for row in rows:
            try:
                value = json.loads(row["activity_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                activities.append(value)
        return activities

    def update_wallet_activity_sync(
        self,
        *,
        user_id: str,
        wallet_address: str,
        newest_signature: Optional[str],
        oldest_signature: Optional[str],
        oldest_block_time: Optional[int],
        history_complete: bool,
        last_error: Optional[str] = None,
        advance_oldest: bool = False,
        chain: str = "solana",
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self.connect() as conn:
            count_row = conn.execute(
                select(func.count().label("count"))
                .select_from(wallet_activity_ledger)
                .where(
                    wallet_activity_ledger.c.chain == chain,
                    wallet_activity_ledger.c.user_id == user_id,
                    wallet_activity_ledger.c.wallet_address == wallet_address,
                )
            ).fetchone()
            synced_count = int(count_row["count"] if count_row else 0)
            stmt = dialect_insert(conn, wallet_activity_sync).values(
                chain=chain,
                user_id=user_id,
                wallet_address=wallet_address,
                newest_signature=newest_signature,
                oldest_signature=oldest_signature,
                oldest_block_time=oldest_block_time,
                history_complete=1 if history_complete else 0,
                synced_count=synced_count,
                last_error=last_error,
                updated_at=now,
            )
            sig_whens = []
            time_whens = []
            if advance_oldest:
                sig_whens.append(
                    (
                        stmt.excluded.oldest_signature.is_not(None),
                        stmt.excluded.oldest_signature,
                    )
                )
                time_whens.append(
                    (
                        stmt.excluded.oldest_block_time.is_not(None),
                        stmt.excluded.oldest_block_time,
                    )
                )
            oldest_block_cond = stmt.excluded.oldest_block_time.is_not(None) & (
                wallet_activity_sync.c.oldest_block_time.is_(None)
                | (
                    stmt.excluded.oldest_block_time
                    <= wallet_activity_sync.c.oldest_block_time
                )
            )
            sig_whens.append((oldest_block_cond, stmt.excluded.oldest_signature))
            time_whens.append((oldest_block_cond, stmt.excluded.oldest_block_time))
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    wallet_activity_sync.c.chain,
                    wallet_activity_sync.c.user_id,
                    wallet_activity_sync.c.wallet_address,
                ],
                set_={
                    "newest_signature": func.coalesce(
                        stmt.excluded.newest_signature,
                        wallet_activity_sync.c.newest_signature,
                    ),
                    "oldest_signature": case(
                        *sig_whens,
                        else_=wallet_activity_sync.c.oldest_signature,
                    ),
                    "oldest_block_time": case(
                        *time_whens,
                        else_=wallet_activity_sync.c.oldest_block_time,
                    ),
                    "history_complete": case(
                        (
                            stmt.excluded.history_complete
                            > wallet_activity_sync.c.history_complete,
                            stmt.excluded.history_complete,
                        ),
                        else_=wallet_activity_sync.c.history_complete,
                    ),
                    "synced_count": stmt.excluded.synced_count,
                    "last_error": stmt.excluded.last_error,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            conn.execute(stmt)
            conn.commit()
        return self.get_wallet_activity_sync(
            user_id=user_id,
            wallet_address=wallet_address,
            chain=chain,
        )

    def get_wallet_activity_sync(
        self,
        *,
        user_id: str,
        wallet_address: str,
        chain: str = "solana",
    ) -> Dict[str, Any]:
        stmt = select(wallet_activity_sync).where(
            wallet_activity_sync.c.chain == chain,
            wallet_activity_sync.c.user_id == user_id,
            wallet_activity_sync.c.wallet_address == wallet_address,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        if not row:
            return {
                "chain": chain,
                "user_id": user_id,
                "wallet_address": wallet_address,
                "history_complete": False,
                "synced_count": 0,
                "updated_at": None,
            }
        data = dict(row)
        data["history_complete"] = bool(data.get("history_complete"))
        return data

    def delete_portfolio_checkpoint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        chain: str | None = "solana",
        conn: Any = None,
    ) -> None:
        stmt = delete(portfolio_cost_checkpoints).where(
            portfolio_cost_checkpoints.c.user_id == user_id,
            portfolio_cost_checkpoints.c.wallet_address == wallet_address,
        )
        if chain is not None:
            stmt = stmt.where(portfolio_cost_checkpoints.c.chain == chain)
        if conn is not None:
            conn.execute(stmt)
            return
        with self.connect() as active_conn:
            active_conn.execute(stmt)
            active_conn.commit()

    def get_portfolio_checkpoint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        chain: str = "solana",
    ) -> Optional[Dict[str, Any]]:
        stmt = select(portfolio_cost_checkpoints).where(
            portfolio_cost_checkpoints.c.chain == chain,
            portfolio_cost_checkpoints.c.user_id == user_id,
            portfolio_cost_checkpoints.c.wallet_address == wallet_address,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        return dict(row) if row else None

    def save_portfolio_checkpoint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        schema_version: int,
        activity_count: int,
        fingerprint: str,
        state_json: str,
        chain: str = "solana",
    ) -> None:
        now = _utc_now_iso()
        with self.connect() as conn:
            stmt = dialect_insert(conn, portfolio_cost_checkpoints).values(
                chain=chain,
                user_id=user_id,
                wallet_address=wallet_address,
                schema_version=int(schema_version),
                activity_count=int(activity_count),
                fingerprint=fingerprint,
                state_json=state_json,
                updated_at=now,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[
                    portfolio_cost_checkpoints.c.chain,
                    portfolio_cost_checkpoints.c.user_id,
                    portfolio_cost_checkpoints.c.wallet_address,
                ],
                set_={
                    "schema_version": stmt.excluded.schema_version,
                    "activity_count": stmt.excluded.activity_count,
                    "fingerprint": stmt.excluded.fingerprint,
                    "state_json": stmt.excluded.state_json,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            conn.execute(stmt)
            conn.commit()

    def get_portfolio_ledger_fingerprint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        schema_version: int = 1,
        chain: str = "solana",
    ) -> str:
        with self.connect() as conn:
            ledger_row = conn.execute(
                select(
                    func.count().label("cnt"),
                    func.coalesce(
                        func.max(wallet_activity_ledger.c.updated_at), ""
                    ).label("max_u"),
                    func.coalesce(
                        func.max(wallet_activity_ledger.c.block_time), 0
                    ).label("max_bt"),
                    func.coalesce(
                        func.min(wallet_activity_ledger.c.block_time), 0
                    ).label("min_bt"),
                ).where(
                    wallet_activity_ledger.c.chain == chain,
                    wallet_activity_ledger.c.user_id == user_id,
                    wallet_activity_ledger.c.wallet_address == wallet_address,
                )
            ).fetchone()
            basis_row = conn.execute(
                select(
                    func.count().label("cnt"),
                    func.coalesce(func.max(wallet_cost_basis.c.updated_at), "").label(
                        "max_u"
                    ),
                ).where(
                    wallet_cost_basis.c.user_id == user_id,
                    wallet_cost_basis.c.wallet_address == wallet_address,
                )
            ).fetchone()
            attr_row = conn.execute(
                select(
                    func.count().label("cnt"),
                    func.coalesce(
                        func.max(trade_attributions.c.updated_at), ""
                    ).label("max_u"),
                ).where(
                    trade_attributions.c.chain == chain,
                    trade_attributions.c.user_id == user_id,
                    trade_attributions.c.wallet_address == wallet_address,
                )
            ).fetchone()
            price_row = conn.execute(
                select(
                    func.count().label("cnt"),
                    func.coalesce(
                        func.max(historical_sol_prices.c.checked_at), 0
                    ).label("max_chk"),
                    func.coalesce(
                        func.sum(
                            case(
                                (historical_sol_prices.c.evidence_json.is_not(None), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ).label("ev_cnt"),
                )
            ).fetchone()
            intents_meta = [0, ""]
            if table_exists(conn, "solana_trade_intents"):
                intent_row = conn.execute(
                    select(
                        func.count().label("cnt"),
                        func.coalesce(
                            func.max(solana_trade_intents.c.confirmed_at), ""
                        ).label("max_c"),
                    ).where(
                        solana_trade_intents.c.user_id == user_id,
                        solana_trade_intents.c.wallet_address == wallet_address,
                        solana_trade_intents.c.state == "confirmed",
                    )
                ).fetchone()
                if intent_row:
                    intents_meta = [
                        int(intent_row["cnt"] or 0),
                        str(intent_row["max_c"] or ""),
                    ]

        payload = {
            "v": int(schema_version),
            "chain": chain,
            "ledger": [
                int(ledger_row["cnt"] or 0) if ledger_row else 0,
                str(ledger_row["max_u"] or "") if ledger_row else "",
                int(ledger_row["max_bt"] or 0) if ledger_row else 0,
                int(ledger_row["min_bt"] or 0) if ledger_row else 0,
            ],
            "basis": [
                int(basis_row["cnt"] or 0) if basis_row else 0,
                str(basis_row["max_u"] or "") if basis_row else "",
            ],
            "attr": [
                int(attr_row["cnt"] or 0) if attr_row else 0,
                str(attr_row["max_u"] or "") if attr_row else "",
            ],
            "prices": [
                int(price_row["cnt"] or 0) if price_row else 0,
                int(price_row["max_chk"] or 0) if price_row else 0,
                int(price_row["ev_cnt"] or 0) if price_row else 0,
            ],
            "confirmed_intents": intents_meta,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
