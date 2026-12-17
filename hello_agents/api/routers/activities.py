"""Noa activities responsibilities."""

from __future__ import annotations
import asyncio
from datetime import datetime, timezone
import json
import logging
import os
import time
from typing import Any, Dict
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.diagnostics as diagnostics_module
import hello_agents.api.portfolio_analytics as portfolio_analytics_module
import hello_agents.api.portfolio_enrichment as portfolio_enrichment_module
import hello_agents.api.services.wallet as wallet_service
import hello_agents.api.solana_activities as solana_activities_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.executors import run_in_external_io
from hello_agents.api.schemas import WalletActivitiesResponse
from hello_agents.api.services.auth import require_auth_user

logger = logging.getLogger(__name__)


def _load_or_build_portfolio_analytics(
    *,
    storage: Any,
    trade_intents: Any,
    user_id: str,
    wallet_address: str,
    token_rows: Any,
    sync_state: Dict[str, Any],
    returned_count: int,
    offset: int,
    sync_prices_deadline: float | None = None,
) -> Dict[str, Any] | None:
    schema_version = portfolio_analytics_module.PORTFOLIO_FOLD_SCHEMA_VERSION
    fingerprint = storage.get_portfolio_ledger_fingerprint(
        user_id=user_id,
        wallet_address=wallet_address,
        schema_version=schema_version,
    )
    checkpoint = storage.get_portfolio_checkpoint(
        user_id=user_id,
        wallet_address=wallet_address,
    )
    if (
        checkpoint
        and int(checkpoint.get("schema_version") or 0) == schema_version
        and checkpoint.get("fingerprint") == fingerprint
    ):
        try:
            payload = json.loads(str(checkpoint.get("state_json") or "{}"))
        except (TypeError, ValueError):
            payload = {}
        fold_raw = payload.get("fold")
        enrichment = payload.get("enrichment")
        if isinstance(fold_raw, dict) and isinstance(enrichment, dict):
            stale_missing_prices = False
            if int(enrichment.get("unavailable_price_count") or 0) > 0:
                try:
                    age = (
                        datetime.now(timezone.utc)
                        - datetime.fromisoformat(str(checkpoint.get("updated_at") or ""))
                    ).total_seconds()
                    stale_missing_prices = age > 300
                except ValueError:
                    stale_missing_prices = True
            pending_prices_live = bool(
                sync_prices_deadline is not None
                and int(enrichment.get("pending_price_count") or 0) > 0
            )
            if not stale_missing_prices and not pending_prices_live:
                activity_count = int(checkpoint.get("activity_count") or 0)
                if activity_count <= 0:
                    return None
                fold = portfolio_analytics_module.deserialize_portfolio_fold(fold_raw)
                analytics = portfolio_analytics_module.finalize_portfolio_analytics(
                    token_rows,
                    fold,
                )
                analytics["history_complete"] = bool(sync_state.get("history_complete"))
                analytics["enrichment"] = dict(enrichment)
                analytics["coverage"] = {
                    "synced_count": int(sync_state.get("synced_count") or 0),
                    "oldest_block_time": sync_state.get("oldest_block_time"),
                    "updated_at": sync_state.get("updated_at"),
                    "enriched_count": int(payload.get("enriched_count") or 0),
                    "analytics_count": activity_count,
                    "returned_count": returned_count,
                    "offset": offset,
                }
                return analytics

    analytics_activities = storage.list_wallet_activities(
        user_id=user_id,
        wallet_address=wallet_address,
        limit=None,
    )
    if not analytics_activities:
        return None
    wallet_service._annotate_activity_sources(
        analytics_activities,
        user_id=user_id,
        wallet_address=wallet_address,
        storage=storage,
        trade_intents=trade_intents,
    )
    if sync_prices_deadline is not None:
        remaining = sync_prices_deadline - time.monotonic()
        if remaining > 0.3:
            portfolio_enrichment_module.sync_historical_sol_prices(
                storage,
                analytics_activities,
                timeout=min(5, remaining),
            )
    enrichment = portfolio_enrichment_module.attach_portfolio_evidence(
        storage,
        analytics_activities,
        user_id,
        wallet_address,
    )
    fold = portfolio_analytics_module.fold_portfolio_activities(analytics_activities)
    analytics = portfolio_analytics_module.finalize_portfolio_analytics(
        token_rows,
        fold,
    )
    enriched_count = sum(bool(row.get("asset_deltas")) for row in analytics_activities)
    analytics_count = len(analytics_activities)
    refreshed_fingerprint = storage.get_portfolio_ledger_fingerprint(
        user_id=user_id,
        wallet_address=wallet_address,
        schema_version=schema_version,
    )
    storage.save_portfolio_checkpoint(
        user_id=user_id,
        wallet_address=wallet_address,
        schema_version=schema_version,
        activity_count=analytics_count,
        fingerprint=refreshed_fingerprint,
        state_json=json.dumps(
            {
                "fold": portfolio_analytics_module.serialize_portfolio_fold(fold),
                "enrichment": enrichment,
                "enriched_count": enriched_count,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
    )
    analytics["history_complete"] = bool(sync_state.get("history_complete"))
    analytics["enrichment"] = enrichment
    analytics["coverage"] = {
        "synced_count": int(sync_state.get("synced_count") or 0),
        "oldest_block_time": sync_state.get("oldest_block_time"),
        "updated_at": sync_state.get("updated_at"),
        "enriched_count": enriched_count,
        "analytics_count": analytics_count,
        "returned_count": returned_count,
        "offset": offset,
    }
    return analytics


def build(services: ApplicationServices):
    app = APIRouter()
    _expensive_endpoint_rate_limit_response = (
        services.expensive_endpoint_rate_limit_response
    )
    _storage = services.storage
    expensive_rate_limits = services.expensive_rate_limits
    profile_store = services.profile_store
    trade_intents = services.trade_intents

    @app.get(
        "/wallet/activities",
        responses={200: {"model": WalletActivitiesResponse}},
    )
    async def wallet_activities(
        req: Request,
        user_id: str | None = Query(None, description="用户 ID"),
        limit: int = Query(20, ge=1, le=100, description="返回条数"),
        offset: int = Query(0, ge=0, le=10000, description="持久化账本分页偏移"),
        backfill: bool = Query(False, description="从当前最旧游标继续同步一页历史"),
        complete_history: bool = Query(False, description="有历史缺口时自动继续一页"),
        x_user_id: str | None = Header(None, alias="x-user-id"),
        auth_uid: str = Depends(require_auth_user),
    ):
        """Phase 2.4：Solana 近期链上活动（签名列表 + 轻量 Swap/Send 分类）。"""
        if user_id and user_id.strip() and user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "user_id 与登录凭证不一致"},
            )
        if x_user_id and x_user_id.strip() and x_user_id.strip() != auth_uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "x-user-id 与登录凭证不一致"},
            )
        uid = str(auth_uid or "").strip()
        if not uid:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 user_id"}
            )
        p = await asyncio.to_thread(profile_store.get, uid)
        connections = list(getattr(p, "wallet_connections", None) or []) if p else []
        address = solana_activities_module.pick_solana_address(connections, uid)
        if not address:
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "address": None,
                    "activities": [],
                    "analytics": portfolio_analytics_module.calculate_portfolio_analytics(
                        [], []
                    ),
                    "error": "未绑定 Solana 地址",
                    "as_of": None,
                    "from_cache": True,
                    "sync_status": "empty",
                }
            )

        def cached_activity_response(sync_error: str | None) -> Any:
            cached = _storage.list_wallet_activities(
                user_id=uid,
                wallet_address=address,
                limit=limit,
                offset=offset,
            )
            if cached:
                wallet_service._annotate_activity_sources(
                    cached,
                    user_id=uid,
                    wallet_address=address,
                    storage=_storage,
                    trade_intents=trade_intents,
                )
            sync_state = _storage.get_wallet_activity_sync(
                user_id=uid,
                wallet_address=address,
            )
            analytics = _load_or_build_portfolio_analytics(
                storage=_storage,
                trade_intents=trade_intents,
                user_id=uid,
                wallet_address=address,
                token_rows=wallet_service._portfolio_token_rows(p),
                sync_state=sync_state,
                returned_count=len(cached),
                offset=offset,
            )
            if analytics is None:
                return None
            payload = {
                "ok": True,
                "user_id": uid,
                "address": address,
                "activities": cached,
                "analytics": analytics,
                "sync": sync_state,
                "from_cache": True,
                "as_of": sync_state.get("updated_at"),
                "sync_status": "error" if sync_error else "cached",
            }
            if sync_error:
                payload["sync_warning"] = sync_error
            return JSONResponse(content=payload)

        # Pagination over already-persisted rows is a local read and must not
        # spend an RPC budget.  The client explicitly sets backfill=true once
        # the local ledger has been exhausted.
        if offset > 0 and not backfill:
            cached_response = await asyncio.to_thread(cached_activity_response, None)
            if cached_response is not None:
                return cached_response

        activity_bucket = (
            "wallet-activities-backfill" if backfill else "wallet-activities-sync"
        )
        limited = await _expensive_endpoint_rate_limit_response(
            req,
            uid,
            bucket=activity_bucket,
            user_limit=(
                expensive_rate_limits.activities_backfill_user
                if backfill
                else expensive_rate_limits.activities_sync_user
            ),
            ip_limit=(
                expensive_rate_limits.activities_backfill_ip
                if backfill
                else expensive_rate_limits.activities_sync_ip
            ),
            code=(
                "WALLET_ACTIVITIES_BACKFILL_RATE_LIMITED"
                if backfill
                else "WALLET_ACTIVITIES_SYNC_RATE_LIMITED"
            ),
        )
        if limited is not None:
            return limited
        try:
            sync_before = await asyncio.to_thread(
                _storage.get_wallet_activity_sync,
                user_id=uid,
                wallet_address=address,
            )
            effective_backfill = backfill or (
                complete_history
                and not sync_before.get("history_complete")
                and bool(sync_before.get("oldest_signature"))
            )
            token_symbols: Dict[str, str] = {}
            token_snapshot = getattr(p, "wallet_tokens_snapshot", None) or {}
            for rows in token_snapshot.values():
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    mint = str(row.get("mint") or "").strip()
                    symbol = str(row.get("symbol") or "").strip()
                    if mint and symbol and "…" not in symbol:
                        token_symbols[mint] = symbol
            try:
                enrich_limit = max(
                    1,
                    min(50, int(os.getenv("SOLANA_ACTIVITY_ENRICH_LIMIT", "12"))),
                )
            except ValueError:
                enrich_limit = 12
            try:
                enrich_workers = max(
                    1,
                    min(8, int(os.getenv("SOLANA_ACTIVITY_ENRICH_WORKERS", "4"))),
                )
            except ValueError:
                enrich_workers = 4
            # Share one time budget across signature sync and detail repair.
            # Already parsed rows must not consume the detail budget on every
            # refresh while older stored transactions never receive their fees.
            details_deadline = asyncio.get_running_loop().time() + 14
            prev_newest = (
                str(sync_before.get("newest_signature") or "").strip() or None
                if not effective_backfill
                else None
            )
            activities = await asyncio.wait_for(
                run_in_external_io(
                    solana_activities_module.fetch_solana_activities,
                    address,
                    rpc=wallet_service._solana_rpc,
                    limit=50,
                    enrich_limit=0,
                    enrich_workers=enrich_workers,
                    token_symbols=token_symbols,
                    deadline_seconds=14,
                    before=(
                        str(sync_before.get("oldest_signature") or "") or None
                        if effective_backfill
                        else None
                    ),
                    until=prev_newest,
                    max_pages=5 if prev_newest else 1,
                ),
                timeout=18,
            )
            await asyncio.to_thread(
                _storage.upsert_wallet_activities,
                user_id=uid,
                wallet_address=address,
                activities=activities,
            )
            timed_rows = [
                row
                for row in activities
                if isinstance(row.get("block_time"), (int, float))
            ]
            oldest_row = (
                min(timed_rows, key=lambda row: int(row["block_time"]))
                if timed_rows
                else (activities[-1] if activities else None)
            )
            sync_state = await asyncio.to_thread(
                _storage.update_wallet_activity_sync,
                user_id=uid,
                wallet_address=address,
                newest_signature=(
                    str(activities[0].get("signature") or "") or None
                    if activities and not effective_backfill
                    else None
                ),
                oldest_signature=(
                    str(oldest_row.get("signature") or "") or None
                    if oldest_row
                    else None
                ),
                oldest_block_time=(
                    int(oldest_row["block_time"])
                    if oldest_row
                    and isinstance(oldest_row.get("block_time"), (int, float))
                    else None
                ),
                history_complete=(
                    bool(sync_before.get("history_complete"))
                    or (prev_newest is None and len(activities) < 50)
                ),
                advance_oldest=effective_backfill,
            )
            remaining = details_deadline - asyncio.get_running_loop().time()
            if remaining > 0:
                detail_candidates: list[Dict[str, Any]] = []
                page_size = 500
                scan_offset = 0
                while len(detail_candidates) < enrich_limit:
                    page = await asyncio.to_thread(
                        _storage.list_wallet_activities,
                        user_id=uid,
                        wallet_address=address,
                        limit=page_size,
                        offset=scan_offset,
                    )
                    if not page:
                        break
                    detail_candidates.extend(
                        row
                        for row in page
                        if type(row.get("fee_evidence_version")) is not int
                        or row["fee_evidence_version"] < 1
                    )
                    if len(page) < page_size:
                        break
                    scan_offset += len(page)
                detail_candidates = detail_candidates[:enrich_limit]
                if detail_candidates:
                    repaired = await asyncio.wait_for(
                        run_in_external_io(
                            solana_activities_module.enrich_solana_activity_rows,
                            address,
                            detail_candidates,
                            rpc=wallet_service._solana_rpc,
                            enrich_limit=enrich_limit,
                            enrich_workers=enrich_workers,
                            token_symbols=token_symbols,
                            deadline_seconds=remaining,
                        ),
                        timeout=remaining + 1,
                    )
                    await asyncio.to_thread(
                        _storage.upsert_wallet_activities,
                        user_id=uid,
                        wallet_address=address,
                        activities=repaired,
                    )
            activities = await asyncio.to_thread(
                _storage.list_wallet_activities,
                user_id=uid,
                wallet_address=address,
                limit=limit,
                offset=offset,
            )
            await asyncio.to_thread(
                wallet_service._annotate_activity_sources,
                activities,
                user_id=uid,
                wallet_address=address,
                storage=_storage,
                trade_intents=trade_intents,
            )
            remaining = max(0.0, details_deadline - asyncio.get_running_loop().time())
            portfolio_rows = wallet_service._portfolio_token_rows(p)
            analytics = await run_in_external_io(
                _load_or_build_portfolio_analytics,
                storage=_storage,
                trade_intents=trade_intents,
                user_id=uid,
                wallet_address=address,
                token_rows=portfolio_rows,
                sync_state=sync_state,
                returned_count=len(activities),
                offset=offset,
                sync_prices_deadline=time.monotonic() + remaining,
            )
            if analytics is None:
                analytics = portfolio_analytics_module.calculate_portfolio_analytics(
                    portfolio_rows, []
                )
                analytics["history_complete"] = bool(sync_state.get("history_complete"))
                analytics["enrichment"] = {
                    "pending_fee_count": 0,
                    "pending_price_count": 0,
                    "unavailable_price_count": 0,
                    "price_source": portfolio_enrichment_module.PRICE_SOURCE,
                    "manual_cost_count": 0,
                }
                analytics["coverage"] = {
                    "synced_count": int(sync_state.get("synced_count") or 0),
                    "oldest_block_time": sync_state.get("oldest_block_time"),
                    "updated_at": sync_state.get("updated_at"),
                    "enriched_count": 0,
                    "analytics_count": 0,
                    "returned_count": len(activities),
                    "offset": offset,
                }
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "address": address,
                    "activities": activities,
                    "analytics": analytics,
                    "sync": sync_state,
                    "from_cache": False,
                    "as_of": sync_state.get("updated_at"),
                    "sync_status": (
                        "fresh" if sync_state.get("history_complete") else "partial"
                    ),
                }
            )
        except asyncio.TimeoutError:
            cached_response = await asyncio.to_thread(
                cached_activity_response,
                "Solana 活动同步超时，当前显示已持久化记录",
            )
            if cached_response is not None:
                return cached_response
            return JSONResponse(
                status_code=504,
                content={
                    "ok": False,
                    "user_id": uid,
                    "address": address,
                    "error": "Solana 活动同步超时，请稍后重试",
                    "as_of": None,
                    "from_cache": False,
                    "sync_status": "error",
                },
            )
        except Exception as exc:
            diagnostics_module._log_safe_failure("solana_activity_sync_failed", exc)
            cached_response = await asyncio.to_thread(
                cached_activity_response,
                "Solana 活动同步失败，当前显示已持久化记录",
            )
            if cached_response is not None:
                return cached_response
            return JSONResponse(
                status_code=502,
                content={
                    "ok": False,
                    "user_id": uid,
                    "address": address,
                    "error": "Solana 活动同步暂时不可用，请稍后重试",
                    "as_of": None,
                    "from_cache": False,
                    "sync_status": "error",
                },
            )

    return app
