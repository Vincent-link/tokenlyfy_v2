"""Noa portfolio responsibilities."""

from __future__ import annotations
import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.portfolio_enrichment as portfolio_enrichment_module
import hello_agents.api.services.wallet as wallet_service
import hello_agents.api.solana_activities as solana_activities_module
import hello_agents.api.wallet_auth as wallet_auth_module
import hello_agents.wallet as wallet_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import (
    CostBasisSaveRequest,
    PortfolioResponse,
    json_body_openapi,
)

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _chat_problem_response = services.chat_problem_response
    _expensive_endpoint_rate_limit_response = (
        services.expensive_endpoint_rate_limit_response
    )
    _storage = services.storage
    auth_store = services.auth_store
    chat_runtime = services.chat_runtime
    expensive_rate_limits = services.expensive_rate_limits
    profile_store = services.profile_store

    @app.get(
        "/wallet/portfolio",
        responses={200: {"model": PortfolioResponse}},
    )
    async def wallet_portfolio(
        req: Request,
        user_id: str | None = Query(None, description="用户 ID"),
        refresh: bool = Query(
            True, description="为 true 时实时 RPC 拉取并回写画像快照"
        ),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """按 user_id 返回资产组合；refresh=true 时与 link 类似拉链上并更新快照。"""
        auth_uid, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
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
        if not p or not (p.wallet_connections or []):
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "connections": [],
                    "summary": "",
                    "by_chain": {},
                    "by_chain_positions": {},
                    "by_chain_tokens": {},
                    "errors": [],
                    "synced_at": p.wallet_synced_at if p else None,
                    "as_of": p.wallet_synced_at if p else None,
                    "from_cache": True,
                    "sync_status": "empty",
                    "coverage": {
                        "connection_count": 0,
                        "chain_count": 0,
                        "error_count": 0,
                    },
                }
            )
        conns = wallet_service._connections_from_profile_rows(
            list(p.wallet_connections)
        )
        if not conns:
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "connections": p.wallet_connections,
                    "summary": "",
                    "by_chain": {},
                    "by_chain_positions": {},
                    "by_chain_tokens": {},
                    "errors": ["无法解析 wallet_connections"],
                    "synced_at": p.wallet_synced_at,
                    "as_of": p.wallet_synced_at,
                    "from_cache": True,
                    "sync_status": "error",
                    "coverage": {
                        "connection_count": len(p.wallet_connections or []),
                        "chain_count": 0,
                        "error_count": 1,
                    },
                }
            )
        if not refresh:
            snap = p.wallet_balance_snapshot or {}
            pos_snap = getattr(p, "wallet_positions_snapshot", None) or {}
            tok_snap = getattr(p, "wallet_tokens_snapshot", None) or {}
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "connections": p.wallet_connections,
                    "summary": "\n\n".join(snap.values()) if snap else "",
                    "by_chain": dict(snap),
                    "by_chain_positions": dict(pos_snap),
                    "by_chain_tokens": dict(tok_snap),
                    "errors": [],
                    "synced_at": p.wallet_synced_at,
                    "as_of": p.wallet_synced_at,
                    "from_cache": True,
                    "sync_status": "cached",
                    "coverage": {
                        "connection_count": len(p.wallet_connections or []),
                        "chain_count": len(snap),
                        "error_count": 0,
                    },
                }
            )
        limited = await _expensive_endpoint_rate_limit_response(
            req,
            uid,
            bucket="wallet-portfolio-refresh",
            user_limit=expensive_rate_limits.portfolio_refresh_user,
            ip_limit=expensive_rate_limits.portfolio_refresh_ip,
            code="WALLET_PORTFOLIO_REFRESH_RATE_LIMITED",
        )
        if limited is not None:
            return limited
        try:
            registry = wallet_module.create_default_registry()
            agg = await asyncio.to_thread(registry.fetch_all_chains, conns)
        except Exception:
            agg = None
        if agg is None or (not agg.by_chain and agg.errors):
            snap = p.wallet_balance_snapshot or {}
            pos_snap = getattr(p, "wallet_positions_snapshot", None) or {}
            tok_snap = getattr(p, "wallet_tokens_snapshot", None) or {}
            errors = (
                list(agg.errors)
                if agg is not None
                else ["链上数据服务暂时不可用，已保留上次成功同步的资产数据"]
            )
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "connections": p.wallet_connections,
                    "summary": "\n\n".join(snap.values()) if snap else "",
                    "by_chain": dict(snap),
                    "by_chain_positions": dict(pos_snap),
                    "by_chain_tokens": dict(tok_snap),
                    "errors": errors,
                    "synced_at": p.wallet_synced_at,
                    "as_of": p.wallet_synced_at,
                    "from_cache": True,
                    "sync_status": "error",
                    "coverage": {
                        "connection_count": len(p.wallet_connections or []),
                        "chain_count": len(snap),
                        "error_count": len(errors),
                    },
                }
            )
        snapshot: Dict[str, str] = {}
        for k, bal in agg.by_chain.items():
            snapshot[k] = bal.to_summary()
        pos_snap = wallet_service._positions_snapshot_from_agg(agg)
        tok_snap = wallet_service._tokens_snapshot_from_agg(agg)
        now = datetime.now(timezone.utc).isoformat()
        await asyncio.to_thread(
            profile_store.update,
            uid,
            wallet_balance_snapshot=snapshot,
            wallet_positions_snapshot=pos_snap,
            wallet_tokens_snapshot=tok_snap,
            wallet_synced_at=now,
        )
        return JSONResponse(
            content={
                "ok": True,
                "user_id": uid,
                "connections": p.wallet_connections,
                "summary": agg.to_summary(),
                "by_chain": snapshot,
                "by_chain_positions": pos_snap,
                "by_chain_tokens": tok_snap,
                "errors": list(agg.errors),
                "synced_at": now,
                "as_of": now,
                "from_cache": False,
                "sync_status": "partial" if agg.errors else "fresh",
                "coverage": {
                    "connection_count": len(p.wallet_connections or []),
                    "chain_count": len(snapshot),
                    "error_count": len(agg.errors),
                },
            }
        )

    @app.get("/wallet/cost-basis")
    async def wallet_cost_basis_list(req: Request):
        uid, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        p = await asyncio.to_thread(profile_store.get, uid)
        address = solana_activities_module.pick_solana_address(
            list(getattr(p, "wallet_connections", None) or []), uid
        )
        rows = await asyncio.to_thread(
            _storage.list_wallet_activities,
            user_id=uid,
            wallet_address=address,
            limit=None,
        )
        records = await asyncio.to_thread(_storage.list_wallet_cost_basis, uid, address)
        return {
            "ok": True,
            "items": portfolio_enrichment_module.cost_basis_candidates(rows, records),
        }

    @app.post(
        "/wallet/cost-basis",
        openapi_extra=json_body_openapi(CostBasisSaveRequest),
    )
    async def wallet_cost_basis_save(req: Request):
        uid, err = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await chat_runtime_module.read_limited_json(req, chat_runtime)
        except chat_runtime_module.ChatRequestProblem as problem:
            return _chat_problem_response(problem)
        if body.get("user_id") and body["user_id"] != uid:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "用户不匹配"}
            )
        signature, mint = body.get("signature"), body.get("mint")
        note = body.get("note", "")
        raw_cost = body.get("cost_usd")
        try:
            cost = Decimal(str(raw_cost)) if raw_cost is not None else None
            if (
                not isinstance(signature, str)
                or not 1 <= len(signature) <= 128
                or not isinstance(mint, str)
                or not 1 <= len(mint) <= 64
                or not isinstance(note, str)
                or len(note) > 500
                or "cost_usd" not in body
                or isinstance(raw_cost, bool)
                or (raw_cost is not None and len(str(raw_cost)) > 64)
                or (
                    cost is not None
                    and (
                        not cost.is_finite()
                        or not 0 <= cost <= 10**15
                        or cost.as_tuple().exponent < -18
                    )
                )
            ):
                raise ValueError()
        except (InvalidOperation, ValueError, TypeError):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "请填写有效的原始总成本（美元）"},
            )
        p = await asyncio.to_thread(profile_store.get, uid)
        address = solana_activities_module.pick_solana_address(
            list(getattr(p, "wallet_connections", None) or []), uid
        )
        rows = await asyncio.to_thread(
            _storage.list_wallet_activities,
            user_id=uid,
            wallet_address=address,
            limit=None,
        )
        candidates = portfolio_enrichment_module.cost_basis_candidates(rows, [])
        if not any(
            row["signature"] == signature and row["mint"] == mint for row in candidates
        ):
            return JSONResponse(
                status_code=404,
                content={"ok": False, "error": "没有找到属于当前钱包的这笔转入记录"},
            )
        await asyncio.to_thread(
            _storage.save_wallet_cost_basis,
            uid,
            address,
            signature,
            mint,
            format(cost, "f") if cost is not None else None,
            note,
        )
        return {"ok": True}

    return app
