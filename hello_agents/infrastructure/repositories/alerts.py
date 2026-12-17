"""Alerts persistence."""

from __future__ import annotations
import json
import logging
from typing import Any, Dict, List, Optional
from sqlalchemy import delete, func, insert, or_, select, update
from hello_agents.infrastructure.database import (
    Repository,
    acquire_write_lock,
    dialect_insert,
)
from hello_agents.infrastructure.tables import (
    alert_notifications,
    price_alerts,
    push_subscriptions,
)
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
        insert_stmt = insert(price_alerts).values(
            id=alert_id,
            user_id=user_id,
            mint=mint,
            symbol=symbol,
            direction=direction,
            threshold_usd=float(threshold_usd),
            status="active",
            one_shot=1,
            last_price_usd=last_price_usd,
            consecutive_hits=0,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
        )
        select_stmt = select(price_alerts).where(price_alerts.c.id == alert_id)
        with self.connect() as conn:
            conn.execute(insert_stmt)
            row = conn.execute(select_stmt).fetchone()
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
        stmt = (
            update(price_alerts)
            .where(
                price_alerts.c.status.in_(("active", "paused")),
                price_alerts.c.expires_at.is_not(None),
                price_alerts.c.expires_at <= effective_now,
            )
            .values(status="expired", consecutive_hits=0, updated_at=effective_now)
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
            conn.commit()
            return int(cursor.rowcount or 0)

    def get_price_alert(
        self, user_id: str, alert_id: str
    ) -> Optional[Dict[str, Any]]:
        now = _utc_now_iso()
        stmt = select(price_alerts).where(
            price_alerts.c.id == alert_id,
            price_alerts.c.user_id == user_id,
        )
        with self.connect() as conn:
            row = conn.execute(stmt).fetchone()
        return self._project_alert_expiry(dict(row), now=now) if row else None

    def list_price_alerts(
        self, user_id: str, *, limit: int = 100
    ) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        stmt = (
            select(price_alerts)
            .where(price_alerts.c.user_id == user_id)
            .order_by(price_alerts.c.created_at.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [self._project_alert_expiry(dict(row), now=now) for row in rows]

    def list_open_price_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        """List all non-expired active/paused alerts for a user without a 100-row history cap."""
        now = _utc_now_iso()
        stmt = (
            select(price_alerts)
            .where(
                price_alerts.c.user_id == user_id,
                price_alerts.c.status.in_(("active", "paused")),
                or_(
                    price_alerts.c.expires_at.is_(None),
                    price_alerts.c.expires_at > now,
                ),
            )
            .order_by(price_alerts.c.created_at.desc())
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [dict(row) for row in rows]

    def list_active_price_alerts(self) -> List[Dict[str, Any]]:
        now = _utc_now_iso()
        stmt = (
            select(price_alerts)
            .where(
                price_alerts.c.status == "active",
                or_(
                    price_alerts.c.expires_at.is_(None),
                    price_alerts.c.expires_at > now,
                ),
            )
            .order_by(price_alerts.c.mint, price_alerts.c.created_at)
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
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
        expire_stmt = (
            update(price_alerts)
            .where(
                price_alerts.c.id == alert_id,
                price_alerts.c.user_id == user_id,
                price_alerts.c.status.in_(("active", "paused")),
                price_alerts.c.expires_at.is_not(None),
                price_alerts.c.expires_at <= now,
            )
            .values(status="expired", consecutive_hits=0, updated_at=now)
        )
        update_stmt = (
            update(price_alerts)
            .where(
                price_alerts.c.id == alert_id,
                price_alerts.c.user_id == user_id,
                price_alerts.c.status.in_(allowed_from),
            )
            .values(status=status, consecutive_hits=0, updated_at=now)
        )
        select_stmt = select(price_alerts).where(
            price_alerts.c.id == alert_id,
            price_alerts.c.user_id == user_id,
        )
        with self.connect() as conn:
            conn.execute(expire_stmt)
            cursor = conn.execute(update_stmt)
            row = conn.execute(select_stmt).fetchone()
            conn.commit()
        return dict(row) if cursor.rowcount and row else None

    def process_price_sample(
        self, alert_id: str, price_usd: float, *, required_hits: int = 2
    ) -> Optional[Dict[str, Any]]:
        """原子记录采样；连续命中后只生成一次通知。"""
        now = _utc_now_iso()
        expire_stmt = (
            update(price_alerts)
            .where(
                price_alerts.c.id == alert_id,
                price_alerts.c.status == "active",
                price_alerts.c.expires_at.is_not(None),
                price_alerts.c.expires_at <= now,
            )
            .values(status="expired", consecutive_hits=0, updated_at=now)
        )
        select_active_stmt = select(price_alerts).where(
            price_alerts.c.id == alert_id,
            price_alerts.c.status == "active",
        )
        with self.connect() as conn:
            acquire_write_lock(conn, f"price_alert:{alert_id}")
            conn.execute(expire_stmt)
            row = conn.execute(select_active_stmt).fetchone()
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
                    update(price_alerts)
                    .where(
                        price_alerts.c.id == alert_id,
                        price_alerts.c.status == "active",
                    )
                    .values(
                        last_price_usd=float(price_usd),
                        consecutive_hits=hits,
                        updated_at=now,
                    )
                )
                conn.commit()
                return None

            cursor = conn.execute(
                update(price_alerts)
                .where(
                    price_alerts.c.id == alert_id,
                    price_alerts.c.status == "active",
                )
                .values(
                    last_price_usd=float(price_usd),
                    consecutive_hits=hits,
                    status="triggered",
                    triggered_at=now,
                    updated_at=now,
                )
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
            notif_stmt = (
                dialect_insert(conn, alert_notifications)
                .values(
                    id=notification_id,
                    alert_id=alert_id,
                    user_id=data["user_id"],
                    title=title,
                    body=body,
                    payload=json.dumps(payload, ensure_ascii=False),
                    created_at=now,
                )
                .on_conflict_do_nothing()
            )
            conn.execute(notif_stmt)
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
        stmt = select(alert_notifications).where(
            alert_notifications.c.user_id == user_id
        )
        if unread_only:
            stmt = stmt.where(alert_notifications.c.read_at.is_(None))
        stmt = stmt.order_by(alert_notifications.c.created_at.desc()).limit(
            max(1, min(int(limit), 100))
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.get("payload") or "{}")
            except Exception:
                item["payload"] = {}
            result.append(item)
        return result

    def mark_alert_notification_read(
        self, user_id: str, notification_id: str
    ) -> bool:
        now = _utc_now_iso()
        stmt = (
            update(alert_notifications)
            .where(
                alert_notifications.c.id == notification_id,
                alert_notifications.c.user_id == user_id,
            )
            .values(read_at=func.coalesce(alert_notifications.c.read_at, now))
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
            conn.commit()
        return cursor.rowcount > 0

    def mark_all_alert_notifications_read(self, user_id: str) -> int:
        stmt = (
            update(alert_notifications)
            .where(
                alert_notifications.c.user_id == user_id,
                alert_notifications.c.read_at.is_(None),
            )
            .values(read_at=_utc_now_iso())
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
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
            acquire_write_lock(
                conn, f"push_endpoint:{endpoint}", f"push_user:{user_id}"
            )
            existing = conn.execute(
                select(push_subscriptions.c.user_id).where(
                    push_subscriptions.c.endpoint == endpoint
                )
            ).fetchone()
            if existing:
                if str(existing["user_id"]) != user_id:
                    raise PushSubscriptionOwnershipConflict(
                        "push endpoint belongs to another user"
                    )
                conn.execute(
                    update(push_subscriptions)
                    .where(
                        push_subscriptions.c.endpoint == endpoint,
                        push_subscriptions.c.user_id == user_id,
                    )
                    .values(p256dh=p256dh, auth=auth, updated_at=now)
                )
                conn.commit()
                return False
            count_row = conn.execute(
                select(func.count().label("count")).where(
                    push_subscriptions.c.user_id == user_id
                )
            ).fetchone()
            if int(count_row["count"] if count_row else 0) >= max_per_user:
                raise PushSubscriptionLimitExceeded("push subscription limit reached")
            conn.execute(
                insert(push_subscriptions).values(
                    endpoint=endpoint,
                    user_id=user_id,
                    p256dh=p256dh,
                    auth=auth,
                    created_at=now,
                    updated_at=now,
                )
            )
            conn.commit()
            return True

    def list_push_subscriptions(self, user_id: str) -> List[Dict[str, Any]]:
        stmt = select(push_subscriptions).where(
            push_subscriptions.c.user_id == user_id
        )
        with self.connect() as conn:
            rows = conn.execute(stmt).fetchall()
        return [dict(row) for row in rows]

    def delete_push_subscription(self, user_id: str, endpoint: str) -> bool:
        stmt = delete(push_subscriptions).where(
            push_subscriptions.c.user_id == user_id,
            push_subscriptions.c.endpoint == endpoint,
        )
        with self.connect() as conn:
            cursor = conn.execute(stmt)
            conn.commit()
        return cursor.rowcount > 0
