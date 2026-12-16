"""Alerts persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional
from hello_agents.infrastructure.database import Repository, acquire_write_lock
from .common import (
    _utc_now_iso,
    PushSubscriptionLimitExceeded,
    PushSubscriptionOwnershipConflict,
)

logger = logging.getLogger(__name__)


class AlertsRepository(Repository):
    def create_price_alert(
        self,
        *,
        alert_id: str,
        user_id: str,
        mint: str,
        symbol: str,
        direction: str,
        threshold_usd: float,
        last_price_usd: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO price_alerts (
                    id, user_id, mint, symbol, direction, threshold_usd, status,
                    one_shot, last_price_usd, consecutive_hits, created_at,
                    updated_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', 1, ?, 0, ?, ?, ?)
                """,
                (
                    alert_id,
                    user_id,
                    mint,
                    symbol,
                    direction,
                    float(threshold_usd),
                    last_price_usd,
                    now,
                    now,
                    expires_at,
                ),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ?", (alert_id,)
            ).fetchone()
            conn.commit()
        return dict(row) if row else {}

    @staticmethod
    def _project_alert_expiry(row: Dict[str, Any], *, now: str) -> Dict[str, Any]:
        """Project expired status on reads without acquiring a SQLite write lock."""
        expires_at = row.get("expires_at")
        if (
            row.get("status") in {"active", "paused"}
            and expires_at is not None
            and str(expires_at) <= now
        ):
            projected = dict(row)
            projected["status"] = "expired"
            projected["consecutive_hits"] = 0
            return projected
        return row

    def expire_due_price_alerts(self, *, now: Optional[str] = None) -> int:
        """Materialize expired price alerts in background maintenance ticks."""
        effective_now = now or _utc_now_iso()
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE status IN ('active', 'paused')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (effective_now, effective_now),
            )
            conn.commit()
            return int(cursor.rowcount or 0)

    def get_price_alert(self, user_id: str, alert_id: str) -> Optional[Dict[str, Any]]:
        now = _utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
        return self._project_alert_expiry(dict(row), now=now) if row else None

    def list_price_alerts(
        self, user_id: str, *, limit: int = 100
    ) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM price_alerts WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [self._project_alert_expiry(dict(row), now=now) for row in rows]

    def list_open_price_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        """List all non-expired active/paused alerts for a user without a 100-row history cap."""
        now = _utc_now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM price_alerts
                WHERE user_id = ? AND status IN ('active', 'paused')
                  AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY created_at DESC
                """,
                (user_id, now),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_active_price_alerts(self) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM price_alerts
                WHERE status = 'active' AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY mint, created_at
                """,
                (now,),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_price_alert_status(
        self, user_id: str, alert_id: str, status: str
    ) -> Optional[Dict[str, Any]]:
        if status not in {"active", "paused", "cancelled"}:
            return None
        allowed_from = {
            "active": ("paused",),
            "paused": ("active",),
            "cancelled": ("active", "paused"),
        }[status]
        now = _utc_now_iso()
        placeholders = ",".join("?" for _ in allowed_from)
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND user_id = ? AND status IN ('active', 'paused')
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, alert_id, user_id, now),
            )
            cursor = conn.execute(
                f"""
                UPDATE price_alerts SET status = ?, consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND user_id = ? AND status IN ({placeholders})
                """,
                (status, now, alert_id, user_id, *allowed_from),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            ).fetchone()
            conn.commit()
        return dict(row) if cursor.rowcount and row else None

    def process_price_sample(
        self, alert_id: str, price_usd: float, *, required_hits: int = 2
    ) -> Optional[Dict[str, Any]]:
        """原子记录采样；连续命中后只生成一次通知。"""
        now = _utc_now_iso()
        with self.connect() as conn:
            acquire_write_lock(conn, f"price_alert:{alert_id}")
            conn.execute(
                """
                UPDATE price_alerts
                SET status = 'expired', consecutive_hits = 0, updated_at = ?
                WHERE id = ? AND status = 'active'
                  AND expires_at IS NOT NULL AND expires_at <= ?
                """,
                (now, alert_id, now),
            )
            row = conn.execute(
                "SELECT * FROM price_alerts WHERE id = ? AND status = 'active'",
                (alert_id,),
            ).fetchone()
            if not row:
                conn.commit()
                return None
            data = dict(row)
            direction = str(data.get("direction") or "")
            threshold = float(data.get("threshold_usd") or 0)
            met = (
                price_usd <= threshold
                if direction == "below"
                else price_usd >= threshold
            )
            hits = int(data.get("consecutive_hits") or 0) + 1 if met else 0
            if hits < max(1, int(required_hits)):
                conn.execute(
                    """
                    UPDATE price_alerts SET last_price_usd = ?, consecutive_hits = ?, updated_at = ?
                    WHERE id = ? AND status = 'active'
                    """,
                    (float(price_usd), hits, now, alert_id),
                )
                conn.commit()
                return None

            cursor = conn.execute(
                """
                UPDATE price_alerts
                SET last_price_usd = ?, consecutive_hits = ?, status = 'triggered',
                    triggered_at = ?, updated_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (float(price_usd), hits, now, now, alert_id),
            )
            if cursor.rowcount != 1:
                conn.commit()
                return None
            symbol = str(data.get("symbol") or "代币")
            direction_label = "跌破" if direction == "below" else "涨破"
            title = f"{symbol} 价格提醒"
            body = (
                f"{symbol} 已{direction_label} ${threshold:g}，当前约 ${price_usd:g}。"
            )
            notification_id = f"{alert_id}:triggered"
            payload = {
                "alert_id": alert_id,
                "symbol": symbol,
                "mint": data.get("mint"),
                "price_usd": float(price_usd),
                "threshold_usd": threshold,
                "direction": direction,
                "url": "/chat",
            }
            conn.execute(
                """
                INSERT OR IGNORE INTO alert_notifications (
                    id, alert_id, user_id, title, body, payload, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    notification_id,
                    alert_id,
                    data["user_id"],
                    title,
                    body,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        return {
            "id": notification_id,
            "alert_id": alert_id,
            "user_id": data["user_id"],
            "title": title,
            "body": body,
            "payload": payload,
            "created_at": now,
            "read_at": None,
        }

    def list_alert_notifications(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50
    ) -> List[Dict[str, Any]]:
        unread = " AND read_at IS NULL" if unread_only else ""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM alert_notifications WHERE user_id = ?"
                + unread
                + " ORDER BY created_at DESC LIMIT ?",
                (user_id, max(1, min(int(limit), 100))),
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.get("payload") or "{}")
            except Exception:
                item["payload"] = {}
            result.append(item)
        return result

    def mark_alert_notification_read(self, user_id: str, notification_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE alert_notifications SET read_at = COALESCE(read_at, ?)
                WHERE id = ? AND user_id = ?
                """,
                (_utc_now_iso(), notification_id, user_id),
            )
            conn.commit()
        return cursor.rowcount > 0

    def mark_all_alert_notifications_read(self, user_id: str) -> int:
        with self.connect() as conn:
            cursor = conn.execute(
                """
                UPDATE alert_notifications SET read_at = ?
                WHERE user_id = ? AND read_at IS NULL
                """,
                (_utc_now_iso(), user_id),
            )
            conn.commit()
        return int(cursor.rowcount)

    def upsert_push_subscription(
        self,
        *,
        user_id: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        max_per_user: int = 10,
    ) -> bool:
        """Create/update an endpoint without allowing endpoint theft or quota races.

        Returns ``True`` for a new endpoint and ``False`` for an update.
        """

        max_per_user = max(1, min(int(max_per_user), 100))
        now = _utc_now_iso()
        with self.connect() as conn:
            acquire_write_lock(conn, f"push_endpoint:{endpoint}", f"push_user:{user_id}")
            existing = conn.execute(
                "SELECT user_id FROM push_subscriptions WHERE endpoint = ?",
                (endpoint,),
            ).fetchone()
            if existing:
                if str(existing["user_id"]) != user_id:
                    raise PushSubscriptionOwnershipConflict(
                        "push endpoint belongs to another user"
                    )
                conn.execute(
                    """
                    UPDATE push_subscriptions
                    SET p256dh = ?, auth = ?, updated_at = ?
                    WHERE endpoint = ? AND user_id = ?
                    """,
                    (p256dh, auth, now, endpoint, user_id),
                )
                conn.commit()
                return False
            count_row = conn.execute(
                "SELECT COUNT(*) AS count FROM push_subscriptions WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if int(count_row["count"] if count_row else 0) >= max_per_user:
                raise PushSubscriptionLimitExceeded("push subscription limit reached")
            conn.execute(
                """
                INSERT INTO push_subscriptions (
                    endpoint, user_id, p256dh, auth, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (endpoint, user_id, p256dh, auth, now, now),
            )
            conn.commit()
            return True

    def list_push_subscriptions(self, user_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM push_subscriptions WHERE user_id = ?", (user_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_push_subscription(self, user_id: str, endpoint: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                (user_id, endpoint),
            )
            conn.commit()
        return cursor.rowcount > 0
