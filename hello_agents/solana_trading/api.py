"""FastAPI router for the Solana trading domain."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from hello_agents.api.wallet_auth import extract_bearer_token, require_auth_user
from hello_agents.api.rate_limit import SlidingWindowRateLimiter

from .jupiter import JupiterError
from .models import SwapExecutionRequest, SwapOrderRequest
from .service import SolanaTradingService, TradingPolicyError


def build_solana_trading_router(
    service: SolanaTradingService,
    auth_store: Any,
    rate_limiter: SlidingWindowRateLimiter | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/trading/solana", tags=["solana-trading"])
    limiter = rate_limiter or SlidingWindowRateLimiter()

    def auth(request: Request) -> tuple[str, str] | JSONResponse:
        user_id, error = require_auth_user(request.headers, auth_store)
        if error or not user_id:
            return JSONResponse(status_code=401, content={"ok": False, "error": error or "未登录"})
        token = extract_bearer_token(request.headers) or ""
        session = auth_store.get_session(token)
        if not session or not session.get("address"):
            return JSONResponse(status_code=401, content={"ok": False, "error": "登录会话缺少钱包地址"})
        return user_id, str(session["address"])

    def public_limit(request: Request, action: str, *, limit: int) -> JSONResponse | None:
        client_host = getattr(request.client, "host", None) or "unknown"
        if limiter.allow(f"solana-public:{action}:{client_host}", limit=limit, window_seconds=60):
            return None
        return JSONResponse(status_code=429, content={"ok": False, "error": "请求过于频繁，请稍后重试"})

    @router.get("/tokens/search")
    async def search_tokens(
        request: Request,
        q: str = Query(""),
        limit: int = Query(20, ge=1, le=50),
    ):
        limited = public_limit(request, "search", limit=60)
        if limited:
            return limited
        query = q.strip() or "SOL,USDC,USDT,JUP"
        try:
            return {"ok": True, "query": q, "tokens": await service.search(query, limit=limit)}
        except JupiterError as exc:
            return _error(exc)

    @router.get("/tokens/{mint}/risk")
    async def token_risk(mint: str, request: Request):
        limited = public_limit(request, "risk", limit=60)
        if limited:
            return limited
        try:
            token = await service.token(mint.strip())
            from .risk import assess_token_risk

            risk = assess_token_risk(token)
            return {
                "ok": True,
                "token": token.model_dump(mode="json"),
                "risk": risk.model_dump(mode="json"),
            }
        except (JupiterError, ValueError) as exc:
            return _error(exc)

    @router.get("/discover")
    async def discover(
        request: Request,
        category: str = Query("toporganicscore"),
        interval: str = Query("1h"),
        limit: int = Query(10, ge=1, le=25),
    ):
        limited = public_limit(request, "discover", limit=30)
        if limited:
            return limited
        try:
            items = await service.discover(category=category, interval=interval, limit=limit)
            return {
                "ok": True,
                "category": category,
                "interval": interval,
                "disclaimer": "候选资产基于可解释指标筛选，不代表收益承诺或投资建议。",
                "candidates": [item.model_dump(mode="json") for item in items],
            }
        except (JupiterError, ValueError) as exc:
            return _error(exc)

    @router.post("/swap/preview")
    async def preview(request: Request):
        identity = auth(request)
        if isinstance(identity, JSONResponse):
            return identity
        try:
            body = await request.json()
            payload = SwapOrderRequest.model_validate(_snake_swap_body(body))
            result = await service.preview(payload)
            return {"ok": True, **result}
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)

    @router.post("/swap/order")
    async def order(request: Request):
        identity = auth(request)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not limiter.allow(f"swap-order:{user_id}", limit=10, window_seconds=60):
            return JSONResponse(status_code=429, content={"ok": False, "error": "创建交易过于频繁，请稍后重试"})
        try:
            body = await request.json()
            payload = SwapOrderRequest.model_validate(_snake_swap_body(body))
            result = await service.create_order(
                user_id=user_id,
                wallet_address=wallet_address,
                request=payload,
            )
            return {"ok": True, **result}
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)

    @router.post("/swap/execute")
    async def execute(request: Request):
        identity = auth(request)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not limiter.allow(f"swap-execute:{user_id}", limit=10, window_seconds=60):
            return JSONResponse(status_code=429, content={"ok": False, "error": "执行交易过于频繁，请稍后重试"})
        try:
            body = await request.json()
            payload = SwapExecutionRequest.model_validate(
                {
                    "request_id": body.get("requestId") or body.get("request_id"),
                    "signed_transaction": body.get("signedTransaction") or body.get("signed_transaction"),
                }
            )
            result = await service.execute(
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=payload.request_id,
                signed_transaction=payload.signed_transaction,
            )
            status_code = 200 if str(result.get("status") or "").lower() == "success" else 422
            return JSONResponse(status_code=status_code, content={"ok": status_code == 200, **result})
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)

    return router


def _snake_swap_body(body: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "input_mint": body.get("inputMint") or body.get("input_mint"),
        "output_mint": body.get("outputMint") or body.get("output_mint"),
        "amount": body.get("amount"),
        "slippage_bps": body.get("slippageBps") or body.get("slippage_bps"),
    }


def _error(exc: Exception, status_code: int | None = None) -> JSONResponse:
    if isinstance(exc, ValidationError):
        message = exc.errors()[0].get("msg", "请求参数无效") if exc.errors() else "请求参数无效"
        code = status_code or 400
    elif isinstance(exc, JupiterError):
        message = str(exc)
        code = status_code or (exc.status_code if exc.status_code and exc.status_code < 500 else 502)
    else:
        message = str(exc)
        code = status_code or 400
    return JSONResponse(status_code=code, content={"ok": False, "error": message})
