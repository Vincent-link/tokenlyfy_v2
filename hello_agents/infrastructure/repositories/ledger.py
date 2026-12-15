"""Ledger persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional, Sequence
from hello_agents.infrastructure.database import Repository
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
            conn.execute(
                """
                INSERT INTO trade_attributions (
                    chain, signature, user_id, wallet_address, source, session_id,
                    request_id, input_mint, output_mint, input_symbol,
                    output_symbol, input_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chain, signature) DO UPDATE SET
                    user_id = excluded.user_id,
                    wallet_address = excluded.wallet_address,
                    source = excluded.source,
                    session_id = COALESCE(excluded.session_id, trade_attributions.session_id),
                    request_id = COALESCE(excluded.request_id, trade_attributions.request_id),
                    input_mint = COALESCE(excluded.input_mint, trade_attributions.input_mint),
                    output_mint = COALESCE(excluded.output_mint, trade_attributions.output_mint),
                    input_symbol = COALESCE(excluded.input_symbol, trade_attributions.input_symbol),
                    output_symbol = COALESCE(excluded.output_symbol, trade_attributions.output_symbol),
                    input_amount = COALESCE(excluded.input_amount, trade_attributions.input_amount),
                    updated_at = excluded.updated_at
                """,
                (
                    chain,
                    sig,
                    uid,
                    wallet,
                    source,
                    session_id,
                    request_id,
                    input_mint,
                    output_mint,
                    input_symbol,
                    output_symbol,
                    input_amount,
                    now,
                    now,
                ),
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
        placeholders = ",".join("?" for _ in clean)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM trade_attributions
                WHERE chain = ? AND user_id = ? AND signature IN ({placeholders})
                """,
                (chain, user_id, *clean),
            ).fetchall()
        return {str(row["signature"]): dict(row) for row in rows}

    def get_historical_sol_prices(
        self, timestamps: Sequence[int]
    ) -> Dict[int, Dict[str, Any]]:
        if not timestamps:
            return {}
        result: Dict[int, Dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(timestamps), 500):
                chunk = timestamps[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM historical_sol_prices WHERE requested_at IN ({placeholders})",
                    chunk,
                ).fetchall()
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
        with self.connect() as conn:
            conn.executemany(
                """INSERT INTO historical_sol_prices VALUES (?, ?, ?)
                   ON CONFLICT(requested_at) DO UPDATE SET evidence_json=excluded.evidence_json,
                   checked_at=excluded.checked_at""",
                [
                    (timestamp, json.dumps(evidence) if evidence else None, checked_at)
                    for timestamp, evidence in prices.items()
                ],
            )

    def list_wallet_cost_basis(
        self, user_id: str, wallet_address: str
    ) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT signature, mint, cost_usd, note, updated_at FROM wallet_cost_basis WHERE user_id=? AND wallet_address=?",
                    (user_id, wallet_address),
                ).fetchall()
            ]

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
                conn.execute(
                    "DELETE FROM wallet_cost_basis WHERE user_id=? AND wallet_address=? AND signature=? AND mint=?",
                    (user_id, wallet_address, signature, mint),
                )
            else:
                conn.execute(
                    """INSERT INTO wallet_cost_basis VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, wallet_address, signature, mint) DO UPDATE SET
                    cost_usd=excluded.cost_usd, note=excluded.note, updated_at=excluded.updated_at""",
                    (
                        user_id,
                        wallet_address,
                        signature,
                        mint,
                        cost_usd,
                        note,
                        _utc_now_iso(),
                    ),
                )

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
                is_postgres = getattr(conn, "dialect", "sqlite") == "postgresql"
                if is_postgres:
                    existing_fee_ver = (
                        "CASE WHEN (CAST(wallet_activity_ledger.activity_json AS JSONB)->>'fee_evidence_version') ~ '^[0-9]+$' "
                        "THEN (CAST(wallet_activity_ledger.activity_json AS JSONB)->>'fee_evidence_version')::INTEGER ELSE 0 END"
                    )
                    incoming_fee_ver = (
                        "CASE WHEN (CAST(excluded.activity_json AS JSONB)->>'fee_evidence_version') ~ '^[0-9]+$' "
                        "THEN (CAST(excluded.activity_json AS JSONB)->>'fee_evidence_version')::INTEGER ELSE 0 END"
                    )
                else:
                    existing_fee_ver = "COALESCE(json_extract(wallet_activity_ledger.activity_json, '$.fee_evidence_version'), 0)"
                    incoming_fee_ver = "COALESCE(json_extract(excluded.activity_json, '$.fee_evidence_version'), 0)"
                conn.execute(
                    f"""
                    INSERT INTO wallet_activity_ledger (
                        chain, signature, user_id, wallet_address, block_time,
                        activity_json, enrichment_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chain, signature, wallet_address) DO UPDATE SET
                        user_id = excluded.user_id,
                        block_time = COALESCE(excluded.block_time, wallet_activity_ledger.block_time),
                        activity_json = CASE
                            WHEN wallet_activity_ledger.enrichment_status = 'enriched'
                                 AND excluded.enrichment_status = 'signature_only'
                            THEN wallet_activity_ledger.activity_json
                            WHEN {existing_fee_ver} > {incoming_fee_ver}
                            THEN wallet_activity_ledger.activity_json
                            ELSE excluded.activity_json
                        END,
                        enrichment_status = CASE
                            WHEN wallet_activity_ledger.enrichment_status = 'enriched'
                            THEN 'enriched'
                            ELSE excluded.enrichment_status
                        END,
                        updated_at = excluded.updated_at
                    """,
                    (
                        chain,
                        signature,
                        user_id,
                        wallet_address,
                        normalized_block_time,
                        json.dumps(activity, ensure_ascii=False),
                        enrichment,
                        now,
                        now,
                    ),
                )
                written += 1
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
        with self.connect() as conn:
            if limit is None:
                rows = conn.execute(
                    """
                    SELECT activity_json FROM wallet_activity_ledger
                    WHERE chain = ? AND user_id = ? AND wallet_address = ?
                    ORDER BY COALESCE(block_time, 0) DESC, created_at DESC
                    """,
                    (chain, user_id, wallet_address),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT activity_json FROM wallet_activity_ledger
                    WHERE chain = ? AND user_id = ? AND wallet_address = ?
                    ORDER BY COALESCE(block_time, 0) DESC, created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (
                        chain,
                        user_id,
                        wallet_address,
                        max(1, min(int(limit), 500)),
                        max(0, int(offset)),
                    ),
                ).fetchall()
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
                """
                SELECT COUNT(*) AS count FROM wallet_activity_ledger
                WHERE chain = ? AND user_id = ? AND wallet_address = ?
                """,
                (chain, user_id, wallet_address),
            ).fetchone()
            synced_count = int(count_row["count"] if count_row else 0)
            conn.execute(
                """
                INSERT INTO wallet_activity_sync (
                    chain, user_id, wallet_address, newest_signature, oldest_signature,
                    oldest_block_time, history_complete, synced_count, last_error, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chain, user_id, wallet_address) DO UPDATE SET
                    newest_signature = COALESCE(excluded.newest_signature, wallet_activity_sync.newest_signature),
                    oldest_signature = CASE
                        WHEN ? = 1
                             AND excluded.oldest_signature IS NOT NULL
                        THEN excluded.oldest_signature
                        WHEN excluded.oldest_block_time IS NOT NULL
                             AND (wallet_activity_sync.oldest_block_time IS NULL
                                  OR excluded.oldest_block_time <= wallet_activity_sync.oldest_block_time)
                        THEN excluded.oldest_signature
                        ELSE wallet_activity_sync.oldest_signature
                    END,
                    oldest_block_time = CASE
                        WHEN ? = 1
                             AND excluded.oldest_block_time IS NOT NULL
                        THEN excluded.oldest_block_time
                        WHEN excluded.oldest_block_time IS NOT NULL
                             AND (wallet_activity_sync.oldest_block_time IS NULL
                                  OR excluded.oldest_block_time <= wallet_activity_sync.oldest_block_time)
                        THEN excluded.oldest_block_time
                        ELSE wallet_activity_sync.oldest_block_time
                    END,
                    history_complete = CASE
                        WHEN excluded.history_complete > wallet_activity_sync.history_complete
                        THEN excluded.history_complete
                        ELSE wallet_activity_sync.history_complete
                    END,
                    synced_count = excluded.synced_count,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    chain,
                    user_id,
                    wallet_address,
                    newest_signature,
                    oldest_signature,
                    oldest_block_time,
                    1 if history_complete else 0,
                    synced_count,
                    last_error,
                    now,
                    1 if advance_oldest else 0,
                    1 if advance_oldest else 0,
                ),
            )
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
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM wallet_activity_sync
                WHERE chain = ? AND user_id = ? AND wallet_address = ?
                """,
                (chain, user_id, wallet_address),
            ).fetchone()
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
