"""Solana price alerts: Jupiter Price V3 polling and Web Push delivery."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

import requests

from .trading_storage import TradingStorage

logger = logging.getLogger(__name__)
SOLANA_MINT_RE = __import__("re").compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def fetch_jupiter_prices_usd(mints: Iterable[str]) -> Dict[str, float]:
    """Fetch at most 50 mints per Jupiter Price V3 request."""
    unique = list(dict.fromkeys(mint for mint in mints if SOLANA_MINT_RE.fullmatch(mint)))
    if not unique:
        return {}
    url = os.getenv("JUPITER_PRICE_URL", "https://api.jup.ag/price/v3")
    api_key = (os.getenv("JUPITER_API_KEY") or "").strip()
    headers = {"x-api-key": api_key} if api_key else {}
    result: Dict[str, float] = {}
    for start in range(0, len(unique), 50):
        batch = unique[start : start + 50]
        response = requests.get(
            url,
            params={"ids": ",".join(batch)},
            headers=headers,
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            continue
        for mint in batch:
            row = payload.get(mint)
            raw_price = row.get("usdPrice") if isinstance(row, dict) else row
            try:
                price = float(raw_price)
            except (TypeError, ValueError):
                continue
            if price > 0:
                result[mint] = price
    return result


class WebPushService:
    """VAPID key lifecycle and best-effort Web Push delivery."""

    def __init__(self, storage: TradingStorage):
        self.storage = storage
        self.subject = os.getenv("WEB_PUSH_VAPID_SUBJECT", "mailto:support@noa.local")
        self.private_key, self.public_key = self._load_or_create_keys()

    def _load_or_create_keys(self) -> tuple[str, str]:
        private_key = (os.getenv("WEB_PUSH_VAPID_PRIVATE_KEY") or "").strip()
        public_key = (os.getenv("WEB_PUSH_VAPID_PUBLIC_KEY") or "").strip()
        if private_key and public_key:
            return private_key.replace("\\n", "\n"), public_key
        stored_private = self.storage.get_app_meta("web_push_vapid_private_key")
        stored_public = self.storage.get_app_meta("web_push_vapid_public_key")
        if stored_private and stored_public:
            return stored_private, stored_public
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            key = ec.generate_private_key(ec.SECP256R1())
            private_key = key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ).decode("ascii")
            point = key.public_key().public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
            public_key = base64.urlsafe_b64encode(point).rstrip(b"=").decode("ascii")
            self.storage.set_app_meta("web_push_vapid_private_key", private_key)
            self.storage.set_app_meta("web_push_vapid_public_key", public_key)
            return private_key, public_key
        except Exception as exc:  # pragma: no cover - deployment dependency failure
            logger.warning("Web Push VAPID unavailable: %s", exc)
            return "", ""

    @property
    def available(self) -> bool:
        return bool(self.private_key and self.public_key)

    def deliver(self, notification: Dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            from pywebpush import WebPushException, webpush
        except ImportError:
            logger.warning("pywebpush is not installed; browser push disabled")
            return
        data = json.dumps(
            {
                "title": notification.get("title"),
                "body": notification.get("body"),
                **dict(notification.get("payload") or {}),
            },
            ensure_ascii=False,
        )
        for subscription in self.storage.list_push_subscriptions(notification["user_id"]):
            info = {
                "endpoint": subscription["endpoint"],
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
            }
            try:
                webpush(
                    subscription_info=info,
                    data=data,
                    vapid_private_key=self.private_key,
                    vapid_claims={"sub": self.subject},
                )
            except WebPushException as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in {404, 410}:
                    self.storage.delete_push_subscription(
                        notification["user_id"], subscription["endpoint"]
                    )
                else:
                    logger.info("Web Push delivery failed: %s", exc)


class PriceAlertMonitor:
    def __init__(self, storage: TradingStorage, push: WebPushService):
        self.storage = storage
        self.push = push
        self.interval_seconds = max(10, int(os.getenv("PRICE_ALERT_INTERVAL_SECONDS", "30")))
        self.required_hits = max(1, int(os.getenv("PRICE_ALERT_REQUIRED_HITS", "2")))
        self._stop = asyncio.Event()

    def tick(self) -> int:
        alerts = self.storage.list_active_price_alerts()
        prices = fetch_jupiter_prices_usd(row["mint"] for row in alerts)
        delivered = 0
        for alert in alerts:
            price = prices.get(str(alert.get("mint") or ""))
            if price is None:
                continue
            notification = self.storage.process_price_sample(
                str(alert["id"]), price, required_hits=self.required_hits
            )
            if notification:
                delivered += 1
                self.push.deliver(notification)
        return delivered

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                try:
                    await asyncio.to_thread(self.tick)
                except Exception as exc:
                    logger.info("price alert monitor tick failed: %s", exc)

    def stop(self) -> None:
        self._stop.set()


def default_alert_expiry_iso(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
