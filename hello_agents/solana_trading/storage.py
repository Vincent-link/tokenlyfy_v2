"""Durable swap intent state, bound to authenticated user and wallet."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class TradeIntentStore:
    def __init__(self, storage: Any, *, ttl_seconds: int = 120) -> None:
        self._storage = storage
        self._ttl_seconds = max(30, min(int(ttl_seconds), 600))
        self._init_schema()

    def _init_schema(self) -> None:
        with self._storage._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS solana_trade_intents (
                    request_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    wallet_address TEXT NOT NULL,
                    input_mint TEXT NOT NULL,
                    output_mint TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    state TEXT NOT NULL,
                    order_json TEXT NOT NULL,
                    execute_json TEXT,
                    signature TEXT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_solana_trade_user
                    ON solana_trade_intents(user_id, created_at);
                """
            )
            conn.commit()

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
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self._ttl_seconds)
        with self._storage._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO solana_trade_intents (
                    request_id, user_id, wallet_address, input_mint, output_mint,
                    amount, state, order_json, created_at, expires_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'awaiting_signature', ?, ?, ?, ?)
                """,
                (
                    request_id,
                    user_id,
                    wallet_address,
                    input_mint,
                    output_mint,
                    amount,
                    json.dumps(order, ensure_ascii=False),
                    _iso(now),
                    _iso(expires),
                    _iso(now),
                ),
            )
            conn.commit()
        return self.get_owned(request_id, user_id, wallet_address) or {}

    def get_owned(self, request_id: str, user_id: str, wallet_address: str) -> Optional[Dict[str, Any]]:
        with self._storage._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM solana_trade_intents
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                """,
                (request_id, user_id, wallet_address),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["order"] = json.loads(data.pop("order_json") or "{}")
        raw_execute = data.pop("execute_json")
        data["execute"] = json.loads(raw_execute) if raw_execute else None
        return data

    def mark_executing(self, request_id: str, user_id: str, wallet_address: str) -> bool:
        now = datetime.now(timezone.utc)
        with self._storage._connect() as conn:
            cur = conn.execute(
                """
                UPDATE solana_trade_intents SET state = 'executing', updated_at = ?
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                  AND state = 'awaiting_signature' AND expires_at >= ?
                """,
                (_iso(now), request_id, user_id, wallet_address, _iso(now)),
            )
            conn.commit()
            return cur.rowcount == 1

    def get_confirmed_by_signature(self, signature: str, user_id: str) -> Optional[Dict[str, Any]]:
        if not signature:
            return None
        with self._storage._connect() as conn:
            row = conn.execute(
                """
                SELECT request_id, user_id, wallet_address, input_mint, output_mint,
                       amount, state, signature, execute_json, created_at, updated_at
                FROM solana_trade_intents
                WHERE signature = ? AND user_id = ? AND state = 'confirmed'
                """,
                (signature, user_id),
            ).fetchone()
        if not row:
            return None
        data = dict(row)
        raw_execute = data.pop("execute_json")
        data["execute"] = json.loads(raw_execute) if raw_execute else None
        return data

    def finish(
        self,
        request_id: str,
        user_id: str,
        wallet_address: str,
        result: Dict[str, Any],
    ) -> None:
        status = str(result.get("status") or "").lower()
        state = "confirmed" if status == "success" else "failed"
        signature = str(result.get("signature") or "").strip() or None
        now = _iso(datetime.now(timezone.utc))
        with self._storage._connect() as conn:
            conn.execute(
                """
                UPDATE solana_trade_intents
                SET state = ?, execute_json = ?, signature = ?, updated_at = ?
                WHERE request_id = ? AND user_id = ? AND wallet_address = ?
                """,
                (
                    state,
                    json.dumps(result, ensure_ascii=False),
                    signature,
                    now,
                    request_id,
                    user_id,
                    wallet_address,
                ),
            )
            conn.commit()
