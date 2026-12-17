"""FastAPI router for the Solana trading domain."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from hello_agents.api.services.auth import lookup_auth_session
from hello_agents.api.wallet_auth import extract_bearer_token
from hello_agents.infrastructure.database import db_operational_errors
from hello_agents.api.rate_limit import (
    RateLimiter,
    SlidingWindowRateLimiter,
    allow_rate_limit,
)

from hello_agents.solana_trading.jupiter import JupiterError
from hello_agents.solana_trading.models import SwapExecutionRequest, SwapOrderRequest
from hello_agents.solana_trading.service import SolanaTradingService
from hello_agents.solana_trading.errors import (
    TradingPolicyError,
    public_error_details,
    public_policy_code,
    public_policy_message,
    public_upstream_code,
    sanitize_execute_result,
)


_logger = logging.getLogger(__name__)
_BASE58_MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")

FRONTEND_QUOTE_TIMEOUT_SECONDS = 10.0
SERVER_DEADLINE_SAFETY_MARGIN_SECONDS = 1.0
FRONTEND_DISCOVERY_TIMEOUT_SECONDS = 8.0
_RPC_PROXY_MAX_BODY_BYTES = 16_384
_ALLOWED_RPC_PROXY_METHODS = frozenset({
    "getAccountInfo",
    "getBalance",
    "getBlockHeight",
    "getEpochInfo",
    "getFeeForMessage",
    "getLatestBlockhash",
    "getMinimumBalanceForRentExemption",
    "getMultipleAccounts",
    "getParsedAccountInfo",
    "getSlot",
    "getSignatureStatuses",
    "getStakeActivation",
    "getTokenAccountBalance",
    "getTokenAccountsByOwner",
    "getTransaction",
    "isBlockhashValid",
    "simulateTransaction",
})


def _bounded_int_from_env(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, min(parsed, maximum))


def _positive_timeout_from_env(name: str, default: float) -> float:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} 必须是有效秒数，当前值为 {raw!r}") from exc
    if not math.isfinite(value) or value <= 0:
        raise RuntimeError(f"{name} 必须是大于 0 的有限秒数")
    return value


@dataclass(frozen=True)
class QuoteRequestBudget:
    """One end-to-end server budget shared by auth, parsing and Jupiter."""

    total_seconds: float
    auth_seconds: float

    def deadline(self, started_at: float) -> float:
        return started_at + self.total_seconds


def configured_quote_request_budget() -> QuoteRequestBudget:
    """Validate the server deadline against the browser's 10-second watchdog.

    The server must finish early enough for its structured error response to reach
    the browser before the browser aborts the request. Invalid deployment values
    fail during router construction instead of silently changing semantics.
    """

    total = _positive_timeout_from_env("SOLANA_QUOTE_TIMEOUT_SECONDS", 8.0)
    maximum = FRONTEND_QUOTE_TIMEOUT_SECONDS - SERVER_DEADLINE_SAFETY_MARGIN_SECONDS
    if total > maximum:
        raise RuntimeError(
            "SOLANA_QUOTE_TIMEOUT_SECONDS 必须不大于 "
            f"{maximum:g} 秒，以早于前端 {FRONTEND_QUOTE_TIMEOUT_SECONDS:g} 秒超时"
        )
    auth = _positive_timeout_from_env("SOLANA_AUTH_TIMEOUT_SECONDS", 1.5)
    if auth >= total:
        raise RuntimeError("SOLANA_AUTH_TIMEOUT_SECONDS 必须小于 SOLANA_QUOTE_TIMEOUT_SECONDS")
    return QuoteRequestBudget(total_seconds=total, auth_seconds=auth)


def configured_quote_timeout_seconds() -> float:
    """Backward-compatible accessor for the validated total request budget."""

    return configured_quote_request_budget().total_seconds


def configured_discovery_timeout_seconds() -> float:
    """Keep discovery failures inside the browser's visible wait budget."""

    timeout = _positive_timeout_from_env("SOLANA_DISCOVERY_TIMEOUT_SECONDS", 6.0)
    maximum = FRONTEND_DISCOVERY_TIMEOUT_SECONDS - SERVER_DEADLINE_SAFETY_MARGIN_SECONDS
    if timeout > maximum:
        raise RuntimeError(
            "SOLANA_DISCOVERY_TIMEOUT_SECONDS 必须不大于 "
            f"{maximum:g} 秒，以早于前端 {FRONTEND_DISCOVERY_TIMEOUT_SECONDS:g} 秒超时"
        )
    return timeout


async def quote_operation_with_deadline(
    operation: Callable[[], Awaitable[Any]],
    *,
    deadline: float,
    timeout_seconds: float,
) -> Any:
    """Run one lazily-created quote operation inside the remaining request budget."""

    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TradingPolicyError(
            "报价服务响应超时，请稍后重新获取报价",
            code="UPSTREAM_TIMEOUT",
            retryable=True,
            http_status=504,
            details={"provider": "jupiter", "timeout_seconds": timeout_seconds},
        )
    try:
        return await asyncio.wait_for(operation(), timeout=remaining)
    except TimeoutError as exc:
        raise TradingPolicyError(
            "报价服务响应超时，请稍后重新获取报价",
            code="UPSTREAM_TIMEOUT",
            retryable=True,
            http_status=504,
            details={"provider": "jupiter", "timeout_seconds": timeout_seconds},
        ) from exc


async def discovery_operation_with_timeout(
    operation: Callable[[], Awaitable[Any]],
    *,
    timeout_seconds: float,
) -> Any:
    """Bound the public discovery feed independently from trade quoting."""

    try:
        return await asyncio.wait_for(operation(), timeout=timeout_seconds)
    except TimeoutError as exc:
        raise TradingPolicyError(
            "候选资产服务响应超时，请稍后重试",
            code="UPSTREAM_TIMEOUT",
            retryable=True,
            http_status=504,
            details={
                "provider": "jupiter",
                "operation": "discovery",
                "timeout_seconds": timeout_seconds,
            },
        ) from exc


def build_solana_trading_router(
    service: SolanaTradingService,
    auth_store: Any,
    rate_limiter: RateLimiter | None = None,
    client_ip_resolver: Callable[[Request], str] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/trading/solana", tags=["solana-trading"])
    limiter = rate_limiter or SlidingWindowRateLimiter()
    request_budget = configured_quote_request_budget()
    discovery_timeout_seconds = configured_discovery_timeout_seconds()
    discover_miss_limit = _bounded_int_from_env(
        "SOLANA_DISCOVERY_RATE_LIMIT_IP",
        30,
        minimum=1,
        maximum=600,
    )
    discover_cached_limit = _bounded_int_from_env(
        "SOLANA_DISCOVERY_CACHED_RATE_LIMIT_IP",
        180,
        minimum=1,
        maximum=1200,
    )
    rpc_proxy_user_limit = _bounded_int_from_env(
        "SOLANA_RPC_PROXY_RATE_LIMIT_USER",
        60,
        minimum=1,
        maximum=600,
    )
    rpc_proxy_ip_limit = _bounded_int_from_env(
        "SOLANA_RPC_PROXY_RATE_LIMIT_IP",
        180,
        minimum=1,
        maximum=1200,
    )

    async def auth(request: Request, *, deadline: float) -> tuple[str, str] | JSONResponse:
        token = extract_bearer_token(request.headers) or ""
        if not token:
            return JSONResponse(status_code=401, content={
                "ok": False,
                "code": "AUTH_REQUIRED",
                "error": "缺少登录凭证，请先使用 Solana 钱包签名登录",
            })
        try:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError
            session = await lookup_auth_session(
                auth_store,
                token,
                timeout_seconds=min(request_budget.auth_seconds, remaining),
            )
        except (TimeoutError, OSError, *db_operational_errors()) as exc:
            _logger.warning(
                "solana_trading_auth_unavailable exception_type=%s trace_id=%s",
                type(exc).__name__,
                getattr(request.state, "trace_id", ""),
            )
            return JSONResponse(status_code=503, content={
                "ok": False,
                "code": "AUTH_UNAVAILABLE",
                "error": "登录状态校验暂时不可用，请稍后重试",
                "retryable": True,
            })
        except Exception as exc:
            _logger.error(
                "solana_trading_auth_failed exception_type=%s",
                type(exc).__name__,
            )
            return JSONResponse(status_code=503, content={
                "ok": False,
                "code": "AUTH_UNAVAILABLE",
                "error": "登录状态校验暂时不可用，请稍后重试",
                "retryable": True,
            })
        if not session:
            return JSONResponse(status_code=401, content={
                "ok": False,
                "code": "AUTH_EXPIRED",
                "error": "登录已过期或无效，请重新签名登录",
            })
        user_id = str(session.get("user_id") or "")
        if not user_id:
            return JSONResponse(status_code=401, content={
                "ok": False,
                "code": "AUTH_EXPIRED",
                "error": "登录会话缺少用户信息，请重新签名登录",
            })
        if not session or not session.get("address"):
            return JSONResponse(status_code=401, content={"ok": False, "error": "登录会话缺少钱包地址"})
        return user_id, str(session["address"])

    async def public_limit(request: Request, action: str, *, limit: int) -> JSONResponse | None:
        client_host = (
            client_ip_resolver(request)
            if client_ip_resolver is not None
            else (getattr(request.client, "host", None) or "unknown")
        )
        if await allow_rate_limit(
            limiter, f"solana-public:{action}:{client_host}", limit=limit, window_seconds=60
        ):
            return None
        return JSONResponse(status_code=429, content={
            "ok": False,
            "code": "RATE_LIMITED",
            "error": "请求过于频繁，请稍后重试",
            "retryable": True,
        })

    @router.get("/tokens/search")
    async def search_tokens(
        request: Request,
        q: str = Query(""),
        limit: int = Query(20, ge=1, le=50),
    ):
        limited = await public_limit(request, "search", limit=60)
        if limited:
            return limited
        query = q.strip() or "SOL,USDC,USDT,JUP"
        try:
            tokens = await discovery_operation_with_timeout(
                lambda: service.search(query, limit=limit),
                timeout_seconds=discovery_timeout_seconds,
            )
            return {"ok": True, "query": q, "tokens": tokens}
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.get("/tokens/{mint}/risk")
    async def token_risk(mint: str, request: Request):
        limited = await public_limit(request, "risk", limit=60)
        if limited:
            return limited
        try:
            cleaned_mint = mint.strip()
            if not _BASE58_MINT_RE.match(cleaned_mint):
                raise ValueError("mint 必须是有效的 Solana Base58 地址")
            token = await discovery_operation_with_timeout(
                lambda: service.token(cleaned_mint),
                timeout_seconds=discovery_timeout_seconds,
            )
            from hello_agents.solana_trading.risk import assess_token_risk

            risk = assess_token_risk(token)
            return {
                "ok": True,
                "token": token.model_dump(mode="json"),
                "risk": risk.model_dump(mode="json"),
            }
        except (JupiterError, ValueError) as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.get("/discover")
    async def discover(
        request: Request,
        category: str = Query("toporganicscore"),
        interval: str = Query("1h"),
        limit: int = Query(10, ge=1, le=25),
    ):
        limited = await public_limit(request, "discover-cached", limit=discover_cached_limit)
        if limited:
            return limited

        def _discovery_response(result: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "ok": True,
                "category": category,
                "interval": interval,
                "disclaimer": "候选资产基于可解释指标筛选，不代表收益承诺或投资建议。",
                "stale": bool(result.get("stale")),
                "cached": bool(result.get("cached")),
                "cached_at": result.get("cached_at"),
                "candidates": [item.model_dump(mode="json") for item in result["candidates"]],
            }

        cached_getter = getattr(service, "get_cached_discovery", None)
        if callable(cached_getter):
            cached_result = cached_getter(category=category, interval=interval, limit=limit)
            if cached_result is not None:
                return _discovery_response(cached_result)
        inflight_checker = getattr(service, "has_inflight_discovery", None)
        coalescing = bool(
            callable(inflight_checker)
            and inflight_checker(category=category, interval=interval, limit=limit)
        )
        if not coalescing:
            limited = await public_limit(request, "discover", limit=discover_miss_limit)
            if limited:
                return limited
        try:
            discover_meta = getattr(service, "discover_with_meta", None)
            if callable(discover_meta):
                result = await discovery_operation_with_timeout(
                    lambda: discover_meta(category=category, interval=interval, limit=limit),
                    timeout_seconds=discovery_timeout_seconds,
                )
            else:
                items = await discovery_operation_with_timeout(
                    lambda: service.discover(category=category, interval=interval, limit=limit),
                    timeout_seconds=discovery_timeout_seconds,
                )
                result = {
                    "candidates": items,
                    "stale": False,
                    "cached": False,
                    "cached_at": None,
                }
            return _discovery_response(result)
        except (JupiterError, TradingPolicyError) as exc:
            should_try_stale = isinstance(exc, JupiterError) or exc.code in {
                "UPSTREAM_TIMEOUT",
                "UPSTREAM_RATE_LIMITED",
                "UPSTREAM_ERROR",
            }
            stale_getter = getattr(service, "get_stale_discovery", None)
            if should_try_stale and callable(stale_getter):
                fallback = stale_getter(category=category, interval=interval, limit=limit)
                if fallback is not None:
                    _logger.warning(
                        "solana_discovery_timeout_served_stale category=%s interval=%s code=%s",
                        category,
                        interval,
                        exc.code or "UPSTREAM_ERROR",
                    )
                    return _discovery_response({**fallback, "stale": True, "cached": True})
            return _error(exc)
        except ValueError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/swap/preview")
    async def preview(request: Request):
        started_at = asyncio.get_running_loop().time()
        deadline = request_budget.deadline(started_at)
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not await allow_rate_limit(
            limiter, f"swap-preview:{user_id}", limit=30, window_seconds=60
        ):
            return JSONResponse(status_code=429, content={
                "ok": False, "code": "RATE_LIMITED",
                "error": "获取报价过于频繁，请稍后重试", "retryable": True,
            })
        try:
            body = await request.json()
            payload = SwapOrderRequest.model_validate(_snake_swap_body(body))
            result = await quote_operation_with_deadline(
                lambda: service.preview(payload, wallet_address=wallet_address),
                deadline=deadline,
                timeout_seconds=request_budget.total_seconds,
            )
            return {"ok": True, **result}
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/swap/order")
    async def order(request: Request):
        started_at = asyncio.get_running_loop().time()
        deadline = request_budget.deadline(started_at)
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not await allow_rate_limit(
            limiter, f"swap-order:{user_id}", limit=10, window_seconds=60
        ):
            return JSONResponse(status_code=429, content={
                "ok": False, "code": "RATE_LIMITED",
                "error": "创建交易过于频繁，请稍后重试", "retryable": True,
            })
        try:
            body = await request.json()
            payload = SwapOrderRequest.model_validate(_snake_swap_body(body))
            result = await quote_operation_with_deadline(
                lambda: service.create_order(
                    user_id=user_id,
                    wallet_address=wallet_address,
                    request=payload,
                ),
                deadline=deadline,
                timeout_seconds=request_budget.total_seconds,
            )
            return {"ok": True, **result}
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/swap/prepare")
    async def prepare(request: Request):
        """Return review terms and the unsigned transaction from one Jupiter Order."""

        started_at = asyncio.get_running_loop().time()
        deadline = request_budget.deadline(started_at)
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not await allow_rate_limit(
            limiter, f"swap-prepare:{user_id}", limit=10, window_seconds=60
        ):
            return JSONResponse(status_code=429, content={
                "ok": False, "code": "RATE_LIMITED",
                "error": "准备交易过于频繁，请稍后重试", "retryable": True,
            })
        try:
            body = await request.json()
            payload = SwapOrderRequest.model_validate(_snake_swap_body(body))
            result = await quote_operation_with_deadline(
                lambda: service.prepare_order(
                    user_id=user_id,
                    wallet_address=wallet_address,
                    request=payload,
                ),
                deadline=deadline,
                timeout_seconds=request_budget.total_seconds,
            )
            return {"ok": True, **result}
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/swap/execute")
    async def execute(request: Request):
        deadline = request_budget.deadline(asyncio.get_running_loop().time())
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not await allow_rate_limit(
            limiter, f"swap-execute:{user_id}", limit=10, window_seconds=60
        ):
            return JSONResponse(status_code=429, content={
                "ok": False, "code": "RATE_LIMITED",
                "error": "执行交易过于频繁，请稍后重试", "retryable": True,
            })
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("请求体必须是 JSON 对象")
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
            intent = await asyncio.to_thread(
                service.intent_status,
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=payload.request_id,
            )
            intent_state = str(intent.get("state") or "")
            status_code = 200 if intent_state == "confirmed" else (422 if intent_state == "failed" else 202)
            execution = sanitize_execute_result(result)
            return JSONResponse(
                status_code=status_code,
                content={
                    "ok": status_code in {200, 202},
                    "status": execution.get("status"),
                    "signature": execution.get("signature"),
                    "totalInputAmount": execution.get("totalInputAmount"),
                    "totalOutputAmount": execution.get("totalOutputAmount"),
                    "intent": intent,
                },
            )
        except (ValidationError, TradingPolicyError, ValueError) as exc:
            return _error(exc, 400)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.get("/swap/intents")
    async def list_intents(request: Request, limit: int = Query(20, ge=1, le=100)):
        deadline = request_budget.deadline(asyncio.get_running_loop().time())
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        try:
            return {
                "ok": True,
                "intents": await asyncio.to_thread(
                    service.list_intents,
                    user_id=user_id,
                    wallet_address=wallet_address,
                    limit=limit,
                ),
            }
        except TradingPolicyError as exc:
            return _error(exc)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.get("/swap/intents/{request_id}")
    async def intent_status(request_id: str, request: Request):
        deadline = request_budget.deadline(asyncio.get_running_loop().time())
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        try:
            return {
                "ok": True,
                "intent": await asyncio.to_thread(
                    service.intent_status,
                    user_id=user_id,
                    wallet_address=wallet_address,
                    request_id=request_id,
                ),
            }
        except TradingPolicyError as exc:
            return _error(exc, 404)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/swap/intents/{request_id}/reconcile")
    async def reconcile_intent(request_id: str, request: Request):
        deadline = request_budget.deadline(asyncio.get_running_loop().time())
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, wallet_address = identity
        if not await allow_rate_limit(
            limiter, f"swap-reconcile:{user_id}", limit=30, window_seconds=60
        ):
            return JSONResponse(status_code=429, content={
                "ok": False, "code": "RATE_LIMITED",
                "error": "状态核对过于频繁，请稍后重试", "retryable": True,
            })
        try:
            intent = await service.reconcile_intent(
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )
            return {"ok": True, "intent": intent}
        except TradingPolicyError as exc:
            return _error(exc, 404)
        except JupiterError as exc:
            return _error(exc)
        except Exception as exc:
            return _error(exc)

    @router.post("/rpc")
    async def solana_rpc_proxy(request: Request):
        started_at = asyncio.get_running_loop().time()
        deadline = request_budget.deadline(started_at)
        identity = await auth(request, deadline=deadline)
        if isinstance(identity, JSONResponse):
            return identity
        user_id, _wallet_address = identity
        client_host = (
            client_ip_resolver(request)
            if client_ip_resolver is not None
            else (getattr(request.client, "host", None) or "unknown")
        )
        if not await allow_rate_limit(
            limiter, f"rpc-proxy:user:{user_id}", limit=rpc_proxy_user_limit, window_seconds=60
        ) or not await allow_rate_limit(
            limiter, f"rpc-proxy:ip:{client_host}", limit=rpc_proxy_ip_limit, window_seconds=60
        ):
            return JSONResponse(
                status_code=429,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32029, "message": "Rate limit exceeded"}},
            )
        raw_body = await request.body()
        if len(raw_body) > _RPC_PROXY_MAX_BODY_BYTES:
            return JSONResponse(
                status_code=413,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request too large"}},
            )
        try:
            body = json.loads(raw_body)
        except (ValueError, TypeError):
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            )
        if not isinstance(body, dict):
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}},
            )
        raw_id = body.get("id")
        req_id = raw_id if type(raw_id) in (str, int) else None
        method = body.get("method")
        allow_send = os.getenv("SOLANA_RPC_PROXY_ALLOW_SEND", "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        method_allowed = isinstance(method, str) and (
            method in _ALLOWED_RPC_PROXY_METHODS or (allow_send and method == "sendTransaction")
        )
        if not method_allowed:
            return JSONResponse(
                status_code=403,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "RPC method not allowed"}},
            )
        params = body.get("params", [])
        if params is None:
            params = []
        if not isinstance(params, list) or len(params) > 4:
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}},
            )
        if (
            method == "getMultipleAccounts"
            and params
            and isinstance(params[0], list)
            and len(params[0]) > 20
        ):
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Too many accounts requested"}},
            )
        try:
            result = await quote_operation_with_deadline(
                lambda: service.rpc_call(method, params),
                deadline=deadline,
                timeout_seconds=request_budget.total_seconds,
            )
            return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": result})
        except TradingPolicyError as exc:
            if exc.code == "UPSTREAM_TIMEOUT":
                return JSONResponse(
                    status_code=504,
                    content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32004, "message": "Solana RPC request timed out"}},
                )
            return JSONResponse(
                status_code=502,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Solana RPC request failed"}},
            )
        except JupiterError as exc:
            if exc.code == "UPSTREAM_TIMEOUT" or exc.status_code == 504:
                return JSONResponse(
                    status_code=504,
                    content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32004, "message": "Solana RPC request timed out"}},
                )
            if exc.code == "UPSTREAM_RATE_LIMITED" or exc.status_code == 429:
                return JSONResponse(
                    status_code=429,
                    content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32029, "message": "Solana RPC rate limited"}},
                )
            return JSONResponse(
                status_code=502,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Solana RPC request failed"}},
            )
        except Exception:
            return JSONResponse(
                status_code=502,
                content={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Solana RPC request failed"}},
            )

    return router


def _snake_swap_body(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    slippage = (
        body["slippageBps"]
        if body.get("slippageBps") is not None
        else body.get("slippage_bps")
    )
    return {
        "input_mint": body.get("inputMint") or body.get("input_mint"),
        "output_mint": body.get("outputMint") or body.get("output_mint"),
        "amount": body.get("amount"),
        "slippage_bps": slippage,
    }


def _error(exc: Exception, status_code: int | None = None) -> JSONResponse:
    if isinstance(exc, ValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        message = first.get("msg", "请求参数无效")
        location = [str(item) for item in first.get("loc", ())]
        public_code = "AMOUNT_INVALID" if "amount" in location else "REQUEST_INVALID"
        code = status_code or 400
        payload = {
            "ok": False,
            "code": public_code,
            "error": message,
            "retryable": False,
            "details": {"field": location[-1] if location else None},
        }
        return JSONResponse(status_code=code, content=payload)
    elif isinstance(exc, TradingPolicyError):
        public_code = public_policy_code(exc.code)
        code = exc.http_status if exc.http_status != 400 else (status_code or 400)
        _logger.warning("solana_trading_policy_error code=%s status=%s reason=%s", public_code, code,
                        public_error_details(exc.details).get("route_reason", "unspecified"))
        return JSONResponse(status_code=code, content={
            "ok": False,
            "code": public_code,
            "error": public_policy_message(public_code),
            "retryable": exc.retryable,
            "details": public_error_details(exc.details),
        })
    elif isinstance(exc, JupiterError):
        inferred_code = exc.code or (
            "UPSTREAM_RATE_LIMITED"
            if exc.status_code == 429 or "too many requests" in str(exc).lower()
            else "UPSTREAM_ERROR"
        )
        public_code = public_upstream_code(inferred_code)
        if public_code == "UPSTREAM_RATE_LIMITED":
            code = status_code or 429
            message = "上游服务请求过于频繁，请稍后重试"
        elif public_code == "UPSTREAM_TIMEOUT":
            code = status_code or 504
            message = "上游服务响应超时，请稍后重试"
        elif public_code == "JUPITER_QUOTES_UNAVAILABLE":
            code = status_code or 422
            message = "当前交易对暂时无法获取可执行报价，请稍后刷新或调整数量"
        else:
            # Upstream 401/403 belongs to our provider credential, not the
            # browser's wallet session. Never expose the raw provider body or
            # make the frontend treat it as a user authentication failure.
            code = status_code or 502
            message = "上游服务暂时不可用，请稍后重试"
        return JSONResponse(status_code=code, content={
            "ok": False,
            "code": public_code,
            "error": message,
            "retryable": True,
            "details": public_error_details({"provider": exc.provider}),
        })
    elif isinstance(exc, ValueError):
        return JSONResponse(status_code=status_code or 400, content={
            "ok": False,
            "code": "REQUEST_INVALID",
            "error": "请求参数无效，请检查后重试",
            "retryable": False,
        })
    else:
        _logger.error(
            "solana_trading_request_failed exception_type=%s",
            type(exc).__name__,
        )
        return JSONResponse(status_code=500, content={
            "ok": False,
            "code": "INTERNAL_ERROR",
            "error": "服务暂时不可用，请稍后重试",
            "retryable": True,
        })
