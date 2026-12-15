"""Noa alerts responsibilities."""

from __future__ import annotations
import asyncio
import json
import logging
import math
import uuid
from typing import Any
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.diagnostics as diagnostics_module
import hello_agents.api.price_alerts as price_alerts_module
import hello_agents.api.trading_storage as trading_storage_module
import hello_agents.api.wallet_auth as wallet_auth_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.rate_limit import allow_rate_limit
from hello_agents.api.schemas import (
    PriceAlertCreateRequest,
    PriceAlertListResponse,
    PriceAlertUpdateRequest,
    PushSubscriptionRequest,
    json_body_openapi,
)

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    auth_store = services.auth_store
    push_service = services.push_service
    rate_limiter = services.rate_limiter

    @app.get(
        "/alerts",
        responses={200: {"model": PriceAlertListResponse}},
    )
    async def list_price_alerts(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        alerts = await asyncio.to_thread(_storage.list_price_alerts, user_id)
        return JSONResponse(content={"ok": True, "alerts": alerts})

    @app.post(
        "/alerts",
        openapi_extra=json_body_openapi(PriceAlertCreateRequest),
    )
    async def create_price_alert(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not await allow_rate_limit(
            rate_limiter, f"price-alert-create:{user_id}", limit=20, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "code": "RATE_LIMITED",
                    "error": "创建价格提醒过于频繁，请稍后重试",
                    "retryable": True,
                },
            )
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        mint = str(body.get("mint") or "").strip()
        symbol = str(body.get("symbol") or "").strip().upper()[:20]
        chain = str(body.get("chain") or "solana").strip().lower()
        direction = str(body.get("direction") or "").strip().lower()
        try:
            threshold = float(body.get("threshold_usd"))
        except (TypeError, ValueError):
            threshold = 0
        if chain != "solana":
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "首版仅支持 Solana 价格提醒"},
            )
        if not price_alerts_module.SOLANA_MINT_RE.fullmatch(mint):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "无效的 Solana mint"}
            )
        if (
            not symbol
            or direction not in {"below", "above"}
            or not math.isfinite(threshold)
            or threshold <= 0
            or threshold > 1_000_000_000_000
        ):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "提醒条件不完整"}
            )
        open_alerts = await asyncio.to_thread(_storage.list_open_price_alerts, user_id)
        duplicates = [
            row
            for row in open_alerts
            if row.get("mint") == mint
            and row.get("direction") == direction
            and float(row.get("threshold_usd") or 0) == threshold
        ]
        if duplicates:
            alert = duplicates[0]
            if alert.get("status") == "paused":
                alert = (
                    await asyncio.to_thread(
                        _storage.set_price_alert_status, user_id, str(alert["id"]), "active"
                    )
                    or alert
                )
            return JSONResponse(content={"ok": True, "alert": alert, "existing": True})
        if len(open_alerts) >= 50:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "error": "最多可保留 50 条进行中或暂停的价格提醒",
                },
            )
        try:
            prices = await asyncio.to_thread(
                price_alerts_module.fetch_jupiter_prices_usd, [mint]
            )
            price = prices.get(mint)
        except Exception as exc:
            diagnostics_module._log_safe_failure("price_alert_validation_failed", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "code": "PRICE_UPSTREAM_UNAVAILABLE",
                    "error": "暂时无法校验实时价格，请稍后重试",
                },
            )
        if price is None:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "Jupiter 暂无该 mint 的价格"},
            )
        alert = await asyncio.to_thread(
            _storage.create_price_alert,
            alert_id=str(uuid.uuid4()),
            user_id=user_id,
            mint=mint,
            symbol=symbol,
            direction=direction,
            threshold_usd=threshold,
            last_price_usd=price,
            expires_at=price_alerts_module.default_alert_expiry_iso(),
        )
        return JSONResponse(
            content={"ok": True, "alert": alert, "current_price_usd": price}
        )

    @app.patch(
        "/alerts/{alert_id}",
        openapi_extra=json_body_openapi(PriceAlertUpdateRequest),
    )
    async def update_price_alert(req: Request, alert_id: str):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not await allow_rate_limit(
            rate_limiter, f"price-alert-update:{user_id}", limit=20, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={
                    "ok": False,
                    "code": "RATE_LIMITED",
                    "error": "更新价格提醒过于频繁，请稍后重试",
                    "retryable": True,
                },
            )
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        status_value = str(body.get("status") or "").strip().lower()
        alert = await asyncio.to_thread(
            _storage.set_price_alert_status, user_id, alert_id, status_value
        )
        if not alert:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "提醒不存在或已触发"}
            )
        return JSONResponse(content={"ok": True, "alert": alert})

    @app.delete("/alerts/{alert_id}")
    async def delete_price_alert(req: Request, alert_id: str):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        alert = await asyncio.to_thread(
            _storage.set_price_alert_status, user_id, alert_id, "cancelled"
        )
        if not alert:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "提醒不存在或已结束"}
            )
        return JSONResponse(content={"ok": True, "alert": alert})

    @app.get("/alerts/notifications")
    async def list_price_alert_notifications(
        req: Request,
        unread_only: bool = Query(False),
        limit: int = Query(50, ge=1, le=100),
    ):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        notifications = await asyncio.to_thread(
            _storage.list_alert_notifications,
            user_id,
            unread_only=unread_only,
            limit=limit,
        )
        return JSONResponse(content={"ok": True, "notifications": notifications})

    @app.post("/alerts/notifications/{notification_id}/read")
    async def read_price_alert_notification(req: Request, notification_id: str):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        ok = await asyncio.to_thread(
            _storage.mark_alert_notification_read, user_id, notification_id
        )
        if not ok:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "通知不存在"}
            )
        return JSONResponse(content={"ok": True})

    @app.post("/alerts/notifications/read-all")
    async def read_all_price_alert_notifications(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        updated = await asyncio.to_thread(
            _storage.mark_all_alert_notifications_read, user_id
        )
        return JSONResponse(content={"ok": True, "updated": updated})

    @app.get("/alerts/push/config")
    async def price_alert_push_config(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        return JSONResponse(
            content={
                "ok": True,
                "available": push_service.available,
                "public_key": push_service.public_key
                if push_service.available
                else None,
            }
        )

    def push_error(status_code: int, code: str, message: str):
        return JSONResponse(
            status_code=status_code,
            content={"ok": False, "code": code, "error": message},
        )

    async def read_push_body(req: Any):
        if req is None:
            return None, push_error(
                400, "INVALID_PUSH_SUBSCRIPTION", "Push 订阅数据无效"
            )
        try:
            content_length = int(req.headers.get("content-length") or "0")
        except (TypeError, ValueError):
            content_length = 0
        if content_length > 8192:
            return None, push_error(413, "PUSH_PAYLOAD_TOO_LARGE", "Push 订阅数据过大")
        try:
            raw = await req.body()
        except Exception:
            return None, push_error(
                400, "INVALID_PUSH_SUBSCRIPTION", "Push 订阅数据无效"
            )
        if len(raw) > 8192:
            return None, push_error(413, "PUSH_PAYLOAD_TOO_LARGE", "Push 订阅数据过大")
        try:
            body = json.loads(raw or b"{}")
        except (TypeError, ValueError, json.JSONDecodeError):
            return None, push_error(
                400, "INVALID_PUSH_SUBSCRIPTION", "Push 订阅数据无效"
            )
        if not isinstance(body, dict):
            return None, push_error(
                400, "INVALID_PUSH_SUBSCRIPTION", "Push 订阅数据无效"
            )
        return body, None

    @app.post(
        "/alerts/push/subscriptions",
        openapi_extra=json_body_openapi(PushSubscriptionRequest),
    )
    async def add_price_alert_push_subscription(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not push_service.available:
            return push_error(503, "PUSH_UNAVAILABLE", "浏览器通知暂不可用")
        body, body_error = await read_push_body(req)
        if body_error:
            return body_error
        endpoint = str(body.get("endpoint") or "")
        keys = body.get("keys") if isinstance(body.get("keys"), dict) else {}
        p256dh = str(keys.get("p256dh") or "")
        auth = str(keys.get("auth") or "")
        try:
            price_alerts_module.validate_push_subscription(endpoint, p256dh, auth)
            created = await asyncio.to_thread(
                _storage.upsert_push_subscription,
                user_id=user_id,
                endpoint=endpoint,
                p256dh=p256dh,
                auth=auth,
                max_per_user=price_alerts_module.push_subscription_limit(),
            )
        except price_alerts_module.PushSubscriptionProblem as exc:
            return push_error(400, exc.code, exc.message)
        except trading_storage_module.PushSubscriptionLimitExceeded:
            return push_error(
                409,
                "PUSH_SUBSCRIPTION_LIMIT",
                "浏览器通知订阅数量已达上限，请先移除旧设备",
            )
        except trading_storage_module.PushSubscriptionOwnershipConflict:
            return push_error(409, "PUSH_SUBSCRIPTION_CONFLICT", "该通知订阅无法注册")
        except Exception as exc:
            diagnostics_module._log_safe_failure("push_subscription_save_failed", exc)
            return push_error(
                503, "PUSH_STORAGE_UNAVAILABLE", "通知订阅暂时无法保存，请稍后重试"
            )
        return JSONResponse(content={"ok": True, "created": created})

    @app.delete(
        "/alerts/push/subscriptions",
        openapi_extra=json_body_openapi(PushSubscriptionRequest),
    )
    async def remove_price_alert_push_subscription(req: Request):
        user_id, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        body, body_error = await read_push_body(req)
        if body_error:
            return body_error
        endpoint = str(body.get("endpoint") or "")
        try:
            price_alerts_module.validate_push_endpoint(endpoint)
            deleted = await asyncio.to_thread(
                _storage.delete_push_subscription, user_id, endpoint
            )
        except price_alerts_module.PushSubscriptionProblem as exc:
            return push_error(400, exc.code, exc.message)
        except Exception as exc:
            diagnostics_module._log_safe_failure("push_subscription_remove_failed", exc)
            return push_error(
                503, "PUSH_STORAGE_UNAVAILABLE", "通知订阅暂时无法移除，请稍后重试"
            )
        return JSONResponse(content={"ok": True, "deleted": deleted})

    return app
