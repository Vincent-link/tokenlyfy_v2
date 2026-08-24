"""
交易助手 HTTP API：钱包连接、对话、会话、用户上下文、资产组合、推荐问题。

运行：uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port 8000
依赖：pip install fastapi uvicorn
"""

from __future__ import annotations

import json
import os
import uuid
import asyncio
import math
import threading
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

try:
    from fastapi import BackgroundTasks as FastAPIBackgroundTasks
except ImportError:  # 保持核心库在未安装 API extra 时仍可导入
    FastAPIBackgroundTasks = Any  # type: ignore[misc,assignment]

from hello_agents.trading import (
    IntentResult,
    classify_trading_intent,
    create_trading_assistant,
    get_fast_model_id,
)
from hello_agents.wallet import ChainId, Connection, create_default_registry, parse_chain_id
from hello_agents.wallet.portfolio_serializers import serialize_portfolio_token_rows

from .recommended_prompts import (
    generate_personalized_recommendations,
    get_recommended_prompts,
    recommendation_context_hash,
)
from .trading_chat_ui import (
    build_safe_follow_up_actions,
    classify_swap_follow_up,
    compute_trading_chat_ui,
    hydrate_legacy_swap_intents,
    asset_refs_from_wallet_snapshot,
    resolve_follow_up_actions,
    resolve_chat_swap_intent,
    resolve_chat_price_alert,
    resolve_chat_price_alert_clarification,
)
from .trading_storage import TradingProfileAdapter, TradingStorage
from .solana_activities import fetch_solana_activities, pick_solana_address
from .portfolio_analytics import calculate_portfolio_analytics
from .post_swap_suggestions import generate_post_swap_suggestions
from .context_budget import prepare_session_context
from .memory_service import MemoryService, public_memory_item
from .price_alerts import (
    PriceAlertMonitor,
    SOLANA_MINT_RE,
    WebPushService,
    default_alert_expiry_iso,
    fetch_jupiter_prices_usd,
)
from .wallet_auth import (
    SESSION_TTL_DAYS,
    WalletAuthStore,
    extract_bearer_token,
    require_auth_user,
    verify_solana_signature,
)

LOCAL_DEV_SIGNATURE = "__local_dev_bypass__"

_TOOL_PROGRESS_LABELS = {
    "get_balance": "正在查询最新钱包余额",
    "discover_solana_assets": "正在获取 Solana 候选资产",
    "inspect_solana_token_risk": "正在执行资产技术检查",
    "compare_solana_tokens": "正在比较候选资产",
    "preview_tx": "正在生成交易预览",
    "request_sign": "正在准备钱包确认说明",
}


def _derive_user_id_from_connections(connections: List[Connection]) -> str:
    """
    按产品规格从主连接（connections[0]）推导稳定 user_id：
    - Solana：addr_sol_ + base58 公钥（保持原样，勿小写）
    - EVM（eip155 等）：addr_evm_ + 十六进制地址小写
    """
    if not connections:
        raise ValueError("connections must not be empty")
    c = connections[0]
    addr = c.address.strip()
    if not addr:
        raise ValueError("empty address")
    if c.chain_id == ChainId.SOLANA:
        return f"addr_sol_{addr}"
    return f"addr_evm_{addr.lower()}"


def _resolve_user_id(body: Dict[str, Any], headers: Any) -> str:
    """已弃用：受保护接口应使用 require_auth_user。仅 health 等保留。"""
    uid = body.get("user_id") if isinstance(body, dict) else None
    if uid:
        return str(uid).strip()
    if hasattr(headers, "get"):
        uid = headers.get("x-user-id") or headers.get("x-session-id")
        if uid:
            return str(uid).strip()
    return "anon_" + uuid.uuid4().hex[:12]


def _cors_origins() -> List[str]:
    raw = os.getenv(
        "TRADING_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,https://38-246-253-74.nip.io",
    )
    return [o.strip() for o in raw.split(",") if o.strip()]


def _wallet_auth_origins() -> List[str]:
    raw = os.getenv("WALLET_AUTH_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return _cors_origins()
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _connections_from_body(body: Dict[str, Any]) -> List[Connection]:
    """从 body.connections 构建 Connection 列表，无效项跳过"""
    raw = body.get("connections") if isinstance(body, dict) else []
    if not isinstance(raw, list):
        return []
    conns: List[Connection] = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        chain_id = parse_chain_id(str(c.get("chain_id", "")).strip())
        address = str(c.get("address", "")).strip()
        if chain_id and address:
            conns.append(Connection(chain_id=chain_id, address=address))
    return conns


def _allow_local_dev_auth_bypass(req: Any, signature: str) -> bool:
    """Only allow signature bypass for local development runs."""
    enabled = os.getenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0").lower() in ("1", "true", "yes")
    if not enabled or signature != LOCAL_DEV_SIGNATURE:
        return False
    client_host = getattr(getattr(req, "client", None), "host", "")
    return client_host in ("127.0.0.1", "::1", "localhost")


def _friendly_llm_error(exc: BaseException) -> str:
    """Map provider auth/billing failures to an actionable Chinese message."""
    raw = str(exc)
    low = raw.lower()
    if (
        "authentication fails" in low
        or "invalid api key" in low
        or "incorrect api key" in low
        or ("api key" in low and "invalid" in low)
        or "401" in low and "auth" in low
    ):
        return (
            "LLM API Key 无效或已过期。请在项目根目录 .env 更新 LLM_API_KEY"
            "（DeepSeek）后重启后端，再重试对话。"
        )
    if "insufficient" in low and ("quota" in low or "balance" in low):
        return "LLM 账户余额或配额不足，请充值 DeepSeek 后再试。"
    return raw


def _probe_llm_api_key() -> Optional[str]:
    """
    Lightweight startup check against the configured OpenAI-compatible provider.
    Returns an error string if the key is missing/rejected; None if OK or skipped.
    """
    key = (os.getenv("LLM_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if not key or key in ("your-api-key-here", "your-deepseek-api-key"):
        return "LLM_API_KEY 未配置或仍为占位符"
    base = (os.getenv("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    try:
        resp = requests.get(
            f"{base}/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=8,
        )
        if resp.status_code == 401:
            return _friendly_llm_error(
                Exception(resp.text or "Authentication Fails, api key invalid")
            )
        if resp.status_code >= 400:
            return f"LLM 探测失败 HTTP {resp.status_code}: {(resp.text or '')[:180]}"
    except Exception as e:
        return f"LLM 探测请求失败: {e}"
    return None


def _connections_from_profile_rows(rows: List[Dict[str, Any]]) -> List[Connection]:
    """从 profile.wallet_connections 构建 Connection 列表"""
    conns: List[Connection] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        chain_id = parse_chain_id(str(row.get("chain_id", "")).strip())
        address = str(row.get("address", "")).strip()
        if chain_id and address:
            conns.append(Connection(chain_id=chain_id, address=address))
    return conns


def _positions_snapshot_from_agg(agg: Any) -> Dict[str, List[Dict[str, Any]]]:
    """ChainBalance.positions -> 可 JSON 序列化的 dict 列表（按链 key）。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for k, bal in agg.by_chain.items():
        pos = getattr(bal, "positions", None) or []
        if pos:
            out[k] = [p.model_dump() for p in pos]
    return out


def _tokens_snapshot_from_agg(agg: Any) -> Dict[str, List[Dict[str, Any]]]:
    """ChainBalance -> 前端代币行（含 logo、名称）。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for k, bal in agg.by_chain.items():
        out[k] = serialize_portfolio_token_rows(bal)
    return out


def _solana_rpc(method: str, params: List[Any]) -> Any:
    """Read Solana RPC data used by wallet activity enrichment."""
    rpc_url = os.getenv("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"
    resp = requests.post(
        rpc_url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("error"):
        raise RuntimeError(json.dumps(data["error"], ensure_ascii=False))
    return data.get("result")


def _sync_wallet_snapshot_if_empty(profile_store: Any, user_id: str) -> None:
    """
    若画像已有 wallet_connections 但 wallet_balance_snapshot 为空，则拉链更新快照。
    避免对话时仅有连接无余额摘要、模型被迫向用户索要 JSON。
    """
    prof = profile_store.get(user_id)
    if not prof or not (prof.wallet_connections or []):
        return
    snap = prof.wallet_balance_snapshot
    if snap:
        return
    conns = _connections_from_profile_rows(list(prof.wallet_connections))
    if not conns:
        return
    try:
        registry = create_default_registry()
        agg = registry.fetch_all_chains(conns)
    except Exception:
        return
    if not agg.by_chain and agg.errors:
        return
    snapshot: Dict[str, str] = {}
    for k, bal in agg.by_chain.items():
        snapshot[k] = bal.to_summary()
    pos_snap = _positions_snapshot_from_agg(agg)
    tok_snap = _tokens_snapshot_from_agg(agg)
    now = datetime.now(timezone.utc).isoformat()
    profile_store.update(
        user_id,
        wallet_balance_snapshot=snapshot,
        wallet_positions_snapshot=pos_snap,
        wallet_tokens_snapshot=tok_snap,
        wallet_synced_at=now,
    )


def _sync_wallet_profile(
    profile_store: Any,
    user_id: str,
    connections: List[Connection],
) -> None:
    """Refresh chain data after login without delaying session issuance."""
    try:
        registry = create_default_registry()
        agg = registry.fetch_all_chains(connections)
    except Exception as exc:
        print(f"[trading-api] wallet background sync failed: {exc}", flush=True)
        return
    if not agg.by_chain and agg.errors:
        print("[trading-api] wallet background sync kept last successful snapshot", flush=True)
        return
    snapshot = {key: balance.to_summary() for key, balance in agg.by_chain.items()}
    profile_store.update(
        user_id,
        wallet_balance_snapshot=snapshot,
        wallet_positions_snapshot=_positions_snapshot_from_agg(agg),
        wallet_tokens_snapshot=_tokens_snapshot_from_agg(agg),
        wallet_synced_at=datetime.now(timezone.utc).isoformat(),
    )


def _trading_system_prompt_extras(profile: Any) -> str:
    """拼接注入交易助手 system 的补充段：余额摘要 + 供 get_balance 使用的 connections JSON。"""
    chunks: List[str] = []
    preference_lines: List[str] = []
    if getattr(profile, "coins", None):
        preference_lines.append("关注资产：" + ", ".join(profile.coins[:10]))
    if getattr(profile, "timeframe", ""):
        preference_lines.append("投资周期：" + str(profile.timeframe))
    if getattr(profile, "risk_preference", ""):
        preference_lines.append("风险偏好：" + str(profile.risk_preference))
    if getattr(profile, "notes", ""):
        preference_lines.append("历史备注：" + str(profile.notes)[:500])
    if preference_lines:
        chunks.append(
            "【兼容旧版用户画像】仅用于个性化分析，不代表交易授权：\n"
            + "\n".join(f"- {line}" for line in preference_lines)
        )
    if profile.wallet_summary_only():
        chunks.append("用户已连接钱包余额（仅供参考）：\n" + profile.wallet_summary_only())
    rows = list(profile.wallet_connections or [])
    if rows:
        payload = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            cid = str(r.get("chain_id", "")).strip()
            addr = str(r.get("address", "")).strip()
            if cid and addr:
                payload.append({"chain_id": cid, "address": addr})
        if payload:
            conns_json = json.dumps(payload, ensure_ascii=False)
            chunks.append(
                "【服务端已绑定钱包】若需调用 get_balance 工具查询最新链上余额，请将参数 connections 设为以下 JSON 字符串"
                "（直接复制整段，不要向用户索要地址或 JSON）：\n"
                + conns_json
            )
    snap = getattr(profile, "wallet_tokens_snapshot", None) or {}
    if isinstance(snap, dict) and snap:
        try:
            snap_json = json.dumps(snap, ensure_ascii=False)
            if len(snap_json) > 8000:
                snap_json = snap_json[:8000] + "…"
            chunks.append(
                "【服务端已知的代币持仓明细（含名称、符号与 logo 元数据；向用户说明持仓时请写名称/符号，不要仅用 mint 地址缩写代替代币名）】\n"
                + snap_json
            )
        except Exception:
            pass
    if rows:
        chunks.append(
            "【界面提示】用户若在网页端已绑定钱包，引导充值时可让用户发送「展示充值二维码」"
            "或点击你提供的充值类快捷建议；收款地址由前端展示服务端登记地址，不要编造地址。"
        )
    return "\n\n".join(chunks) if chunks else ""


# 当前请求对象，由中间件设置，避免路由参数被 FastAPI 误当作 query 校验
_current_request: ContextVar[Any] = ContextVar("current_request", default=None)


def create_app():
    """创建 FastAPI 应用（延迟导入以允许无 fastapi 环境仅用 trading 库）"""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    try:
        from hello_agents.core.deepseek_env import apply_deepseek_model_aliases

        apply_deepseek_model_aliases()
    except Exception:
        pass

    try:
        from fastapi import FastAPI, Header, Query, Request
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.responses import JSONResponse, StreamingResponse
    except ImportError:
        raise ImportError("需要安装 fastapi：pip install fastapi uvicorn")

    app = FastAPI(title="Noa Onchain API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    _storage = TradingStorage()
    profile_store = TradingProfileAdapter(_storage)
    memory_service = MemoryService(_storage)
    push_service = WebPushService(_storage)
    price_alert_monitor = PriceAlertMonitor(_storage, push_service)
    auth_store = WalletAuthStore(_storage, allowed_origins=_wallet_auth_origins())
    from hello_agents.api.rate_limit import SlidingWindowRateLimiter
    from hello_agents.solana_trading import JupiterClient, SolanaTradingService, TradeIntentStore
    from hello_agents.solana_trading.api import build_solana_trading_router

    trade_intents = TradeIntentStore(
        _storage,
        ttl_seconds=int(os.getenv("SOLANA_ORDER_TTL_SECONDS", "120")),
    )
    solana_trading = SolanaTradingService(JupiterClient(), trade_intents)
    rate_limiter = SlidingWindowRateLimiter()
    app.include_router(build_solana_trading_router(solana_trading, auth_store, rate_limiter))

    @app.on_event("startup")
    async def start_price_alert_monitor() -> None:
        enabled = os.getenv("PRICE_ALERT_MONITOR_ENABLED", "1").lower() in ("1", "true", "yes")
        if enabled:
            app.state.price_alert_task = asyncio.create_task(price_alert_monitor.run())

    @app.on_event("shutdown")
    async def stop_price_alert_monitor() -> None:
        price_alert_monitor.stop()
        task = getattr(app.state, "price_alert_task", None)
        if task:
            try:
                await asyncio.wait_for(task, timeout=2)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
    _llm_probe_error = _probe_llm_api_key()
    if _llm_probe_error:
        print(f"[trading-api] WARNING: {_llm_probe_error}", flush=True)
    else:
        print("[trading-api] LLM API key probe: ok", flush=True)

    @app.middleware("http")
    async def set_request_context(request: Request, call_next):
        token = _current_request.set(request)
        try:
            return await call_next(request)
        finally:
            _current_request.reset(token)

    @app.get("/wallet/auth/nonce")
    async def wallet_auth_nonce(
        address: str = Query(..., description="Solana 公钥 base58"),
        origin: str = Query("", description="前端页面 origin，写入签名文案"),
    ):
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        addr = (address or "").strip()
        if not addr:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 address"})
        client_host = getattr(getattr(req, "client", None), "host", "unknown")
        if not rate_limiter.allow(f"wallet-nonce:{client_host}", limit=10, window_seconds=60):
            return JSONResponse(status_code=429, content={"ok": False, "error": "登录请求过于频繁，请稍后重试"})
        request_origin = str(req.headers.get("origin") or origin or "").strip()
        try:
            payload = auth_store.create_nonce(addr, origin=request_origin)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
        return JSONResponse(content={"ok": True, **payload})

    @app.get("/wallet/auth/session")
    async def wallet_auth_session():
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        user_id, err = require_auth_user(req.headers, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        session = auth_store.get_session(extract_bearer_token(req.headers) or "")
        return JSONResponse(
            content={
                "ok": True,
                "user_id": user_id,
                "address": session["address"] if session else None,
                "expires_at": session["expires_at"] if session else None,
            }
        )

    @app.post("/wallet/auth/logout")
    async def wallet_auth_logout():
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        token = extract_bearer_token(req.headers)
        if token:
            auth_store.revoke_token(token)
        response = JSONResponse(content={"ok": True})
        response.delete_cookie("tokenlyfy_session", path="/", samesite="lax")
        return response

    @app.get("/alerts")
    async def list_price_alerts():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        return JSONResponse(content={"ok": True, "alerts": _storage.list_price_alerts(user_id)})

    @app.post("/alerts")
    async def create_price_alert():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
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
            return JSONResponse(status_code=400, content={"ok": False, "error": "首版仅支持 Solana 价格提醒"})
        if not SOLANA_MINT_RE.fullmatch(mint):
            return JSONResponse(status_code=400, content={"ok": False, "error": "无效的 Solana mint"})
        if (
            not symbol
            or direction not in {"below", "above"}
            or not math.isfinite(threshold)
            or threshold <= 0
            or threshold > 1_000_000_000_000
        ):
            return JSONResponse(status_code=400, content={"ok": False, "error": "提醒条件不完整"})
        alerts = _storage.list_price_alerts(user_id)
        duplicates = [
            row for row in alerts
            if row.get("status") in {"active", "paused"}
            and row.get("mint") == mint
            and row.get("direction") == direction
            and float(row.get("threshold_usd") or 0) == threshold
        ]
        if duplicates:
            alert = duplicates[0]
            if alert.get("status") == "paused":
                alert = _storage.set_price_alert_status(user_id, str(alert["id"]), "active") or alert
            return JSONResponse(content={"ok": True, "alert": alert, "existing": True})
        if sum(row.get("status") in {"active", "paused"} for row in alerts) >= 50:
            return JSONResponse(
                status_code=409,
                content={"ok": False, "error": "最多可保留 50 条进行中或暂停的价格提醒"},
            )
        try:
            price = fetch_jupiter_prices_usd([mint]).get(mint)
        except Exception as exc:
            return JSONResponse(
                status_code=503,
                content={"ok": False, "error": f"暂时无法校验实时价格：{str(exc)[:160]}"},
            )
        if price is None:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Jupiter 暂无该 mint 的价格"})
        alert = _storage.create_price_alert(
            alert_id=str(uuid.uuid4()),
            user_id=user_id,
            mint=mint,
            symbol=symbol,
            direction=direction,
            threshold_usd=threshold,
            last_price_usd=price,
            expires_at=default_alert_expiry_iso(),
        )
        return JSONResponse(content={"ok": True, "alert": alert, "current_price_usd": price})

    @app.patch("/alerts/{alert_id}")
    async def update_price_alert(alert_id: str):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        status_value = str(body.get("status") or "").strip().lower()
        alert = _storage.set_price_alert_status(user_id, alert_id, status_value)
        if not alert:
            return JSONResponse(status_code=404, content={"ok": False, "error": "提醒不存在或已触发"})
        return JSONResponse(content={"ok": True, "alert": alert})

    @app.delete("/alerts/{alert_id}")
    async def delete_price_alert(alert_id: str):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        alert = _storage.set_price_alert_status(user_id, alert_id, "cancelled")
        if not alert:
            return JSONResponse(status_code=404, content={"ok": False, "error": "提醒不存在或已结束"})
        return JSONResponse(content={"ok": True, "alert": alert})

    @app.get("/alerts/notifications")
    async def list_price_alert_notifications(
        unread_only: bool = Query(False), limit: int = Query(50, ge=1, le=100)
    ):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        notifications = _storage.list_alert_notifications(
            user_id, unread_only=unread_only, limit=limit
        )
        return JSONResponse(content={"ok": True, "notifications": notifications})

    @app.post("/alerts/notifications/{notification_id}/read")
    async def read_price_alert_notification(notification_id: str):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        ok = _storage.mark_alert_notification_read(user_id, notification_id)
        if not ok:
            return JSONResponse(status_code=404, content={"ok": False, "error": "通知不存在"})
        return JSONResponse(content={"ok": True})

    @app.post("/alerts/notifications/read-all")
    async def read_all_price_alert_notifications():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        updated = _storage.mark_all_alert_notifications_read(user_id)
        return JSONResponse(content={"ok": True, "updated": updated})

    @app.get("/alerts/push/config")
    async def price_alert_push_config():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        return JSONResponse(content={
            "ok": True,
            "available": push_service.available,
            "public_key": push_service.public_key if push_service.available else None,
        })

    @app.post("/alerts/push/subscriptions")
    async def add_price_alert_push_subscription():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        endpoint = str(body.get("endpoint") or "").strip()
        keys = body.get("keys") if isinstance(body.get("keys"), dict) else {}
        p256dh = str(keys.get("p256dh") or "").strip()
        auth = str(keys.get("auth") or "").strip()
        if not endpoint.startswith("https://") or not p256dh or not auth:
            return JSONResponse(status_code=400, content={"ok": False, "error": "无效的 Push 订阅"})
        _storage.upsert_push_subscription(
            user_id=user_id, endpoint=endpoint, p256dh=p256dh, auth=auth
        )
        return JSONResponse(content={"ok": True})

    @app.delete("/alerts/push/subscriptions")
    async def remove_price_alert_push_subscription():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        endpoint = str(body.get("endpoint") or "").strip()
        return JSONResponse(content={
            "ok": _storage.delete_push_subscription(user_id, endpoint)
        })

    @app.post("/wallet/link")
    async def wallet_link(background_tasks: FastAPIBackgroundTasks):
        """
        Web3 登录：body 需含 connections、message、signature。
        校验 ed25519 签名后立即签发会话，余额在后台同步。
        """
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
        except Exception:
            body = {}
        connections = _connections_from_body(body)
        if not connections:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "缺少有效 connections（需 chain_id 与 address）"},
            )
        message = str(body.get("message") or "").strip()
        signature = str(body.get("signature") or "").strip()
        challenge_id = str(body.get("challenge_id") or body.get("request_id") or "").strip()
        if not message or not signature:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "缺少 message 或 signature，请使用 Solana 钱包签名登录"},
            )
        primary = connections[0]
        if primary.chain_id != ChainId.SOLANA:
            return JSONResponse(status_code=400, content={"ok": False, "error": "当前仅支持 Solana 签名登录"})
        address = primary.address.strip()
        local_dev_bypass = _allow_local_dev_auth_bypass(req, signature)
        if not local_dev_bypass:
            if not auth_store.validate_signed_message(address, message, challenge_id=challenge_id):
                return JSONResponse(status_code=400, content={"ok": False, "error": "登录消息无效或 nonce 已过期，请重新获取"})
            if not verify_solana_signature(address, message, signature):
                return JSONResponse(status_code=401, content={"ok": False, "error": "签名验证失败，请确认钱包已解锁并使用正确账户"})
            auth_store.consume_nonce(address, challenge_id=challenge_id)
        try:
            user_id = _derive_user_id_from_connections(connections)
        except ValueError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
        conns_dict = [{"chain_id": c.chain_id.value, "address": c.address} for c in connections]
        profile_store.update(
            user_id,
            wallet_connections=conns_dict,
        )
        session = auth_store.create_session(user_id, address)
        background_tasks.add_task(_sync_wallet_profile, profile_store, user_id, connections)
        expose_bearer = os.getenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0").lower() in (
            "1",
            "true",
            "yes",
        )
        response = JSONResponse(
            content={
                "ok": True,
                "user_id": user_id,
                "auth_token": session["auth_token"] if expose_bearer else None,
                "auth_expires_at": session["expires_at"],
                "connections": conns_dict,
                "summary": "钱包已验证，链上资产正在后台同步",
                "sync_status": "scheduled",
            },
        )
        cookie_secure_mode = os.getenv("WALLET_AUTH_COOKIE_SECURE", "auto").strip().lower()
        forwarded_proto = str(req.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip()
        if cookie_secure_mode in ("1", "true", "yes"):
            secure_cookie = True
        elif cookie_secure_mode in ("0", "false", "no"):
            secure_cookie = False
        else:
            secure_cookie = forwarded_proto == "https" or getattr(req.url, "scheme", "") == "https"
        response.set_cookie(
            "tokenlyfy_session",
            session["auth_token"],
            max_age=SESSION_TTL_DAYS * 24 * 60 * 60,
            httponly=True,
            secure=secure_cookie,
            samesite="lax",
            path="/",
        )
        return response

    async def _execute_chat_turn(
        *,
        user_id: str,
        message: str,
        session_id: str,
        on_event: Any = None,
        cancel_check: Any = None,
    ) -> Dict[str, Any]:
        analysis_steps: List[str] = []

        async def emit(kind: str, **payload: Any) -> None:
            if on_event is not None:
                await on_event({"type": kind, **payload})

        async def status(text: str) -> None:
            analysis_steps.append(text)
            await emit("status", message=text)

        memory_command = await asyncio.to_thread(
            memory_service.handle_command,
            user_id,
            message,
            session_id=session_id,
        )
        if memory_command.get("handled"):
            await status("正在安全更新你的长期记忆")
            reply = str(memory_command.get("reply") or "记忆操作已完成。")
            await emit("answer_delta", delta=reply)
            memory_update = memory_command.get("memory_update") or None
            meta_obj = {
                "quick_actions": [],
                "deposit_card": None,
                "intent": {"intent": "memory_management", "source": "deterministic"},
                "swap_intent": None,
                "analysis_steps": analysis_steps,
                "actions_source": "deterministic",
                "stream_mode": "non_stream",
                "memory_update": memory_update,
            }
            inserted_ids = _storage.append_messages(
                session_id,
                [
                    ("user", message, None),
                    ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
                ],
            )
            return {
                "ok": True,
                "reply": reply,
                "user_id": user_id,
                "session_id": session_id,
                "quick_actions": [],
                "deposit_card": None,
                "intent": meta_obj["intent"],
                "swap_intent": None,
                "analysis_steps": analysis_steps,
                "stream_mode": "non_stream",
                "memory_update": memory_update,
                "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
            }

        await status("正在同步钱包与会话上下文")
        session_context = await asyncio.to_thread(
            prepare_session_context,
            _storage,
            session_id,
            model_id=get_fast_model_id(),
        )
        history = list(session_context.get("messages") or [])
        await asyncio.to_thread(_sync_wallet_snapshot_if_empty, profile_store, user_id)
        profile = profile_store.get(user_id)
        memory_context = await asyncio.to_thread(
            memory_service.build_context,
            user_id,
            message,
            token_budget=int((session_context.get("budget") or {}).get("long_term_memory") or 4_096),
        )
        memory_update = await asyncio.to_thread(memory_service.propose_from_message, message)
        system_prompt_parts: List[str] = []
        if profile:
            profile_prompt = _trading_system_prompt_extras(profile)
            if profile_prompt:
                system_prompt_parts.append(profile_prompt)
        session_summary = str(session_context.get("summary") or "").strip()
        if session_summary:
            system_prompt_parts.append(
                "【当前会话的滚动摘要】仅作为更早对话背景；若与用户当前消息冲突，以当前消息为准：\n"
                + session_summary
            )
        if memory_context.get("prompt"):
            system_prompt_parts.append(str(memory_context["prompt"]))
        if memory_update and memory_update.get("action") == "proposed":
            system_prompt_parts.append(
                "【本轮长期记忆状态】用户本轮陈述中有可选的长期偏好，但服务端尚未保存。"
                "只能说你理解了或会在本轮考虑，绝不能说已记录、已保存或已记住；"
                "是否长期保存由用户在界面卡片中确认。"
            )
        system_prompt_extra = "\n\n".join(system_prompt_parts)
        messages: List[Dict[str, Any]] = list(history) + [{"role": "user", "content": message}]

        history_rows = await asyncio.to_thread(_storage.list_messages, session_id)
        swap_follow_up = classify_swap_follow_up(message)
        wallet_asset_refs = asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        resolved_swap = resolve_chat_swap_intent(
            message,
            history_rows,
            asset_refs=wallet_asset_refs,
        )
        resolved_price_alert = resolve_chat_price_alert(
            message,
            history_rows,
            asset_refs=wallet_asset_refs,
        )
        price_alert_clarification = resolve_chat_price_alert_clarification(
            message,
            history_rows,
            asset_refs=wallet_asset_refs,
        )
        if resolved_price_alert:
            await status("正在准备价格提醒确认卡片")
            symbol = str(resolved_price_alert.get("symbol") or "代币")
            threshold = float(resolved_price_alert.get("threshold_usd") or 0)
            direction_label = "跌破" if resolved_price_alert.get("direction") == "below" else "涨破"
            reply = (
                f"已准备 {symbol} {direction_label} ${threshold:g} 的一次性价格提醒。"
                "请在下方核对代币 mint 与触发条件，再点击「启用提醒」。"
                "提醒只会发送通知，不会自动交易。"
            )
            await emit("intent", intent={"intent": "price_alert", "source": "rules", "confidence": 1.0})
            await emit("answer_delta", delta=reply)
            meta_obj = {
                "quick_actions": [],
                "deposit_card": None,
                "intent": {"intent": "price_alert", "source": "rules", "confidence": 1.0},
                "swap_intent": None,
                "price_alert_draft": resolved_price_alert,
                "analysis_steps": analysis_steps,
                "actions_source": "deterministic",
                "stream_mode": "non_stream",
                "memory_update": memory_update,
            }
            inserted_ids = _storage.append_messages(
                session_id,
                [
                    ("user", message, None),
                    ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
                ],
            )
            return {
                "ok": True,
                "reply": reply,
                "user_id": user_id,
                "session_id": session_id,
                "quick_actions": [],
                "deposit_card": None,
                "swap_intent": None,
                "price_alert_draft": resolved_price_alert,
                "analysis_steps": analysis_steps,
                "stream_mode": "non_stream",
                "memory_update": memory_update,
                "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
            }
        if price_alert_clarification:
            await status("正在读取当前价格并准备提醒选项")
            symbol = str(price_alert_clarification.get("symbol") or "代币")
            mint = str(price_alert_clarification.get("mint") or "")
            direction = price_alert_clarification.get("direction")
            try:
                current_price = (await asyncio.to_thread(fetch_jupiter_prices_usd, [mint])).get(mint)
            except Exception:
                current_price = None

            quick_actions: List[Dict[str, Any]] = []
            if current_price and current_price > 0:
                def format_threshold(value: float) -> str:
                    return f"{value:.10f}".rstrip("0").rstrip(".")

                direction_value = "above" if direction == "above" else "below"
                direction_label = "涨破" if direction_value == "above" else "跌破"
                verb = "上涨" if direction_value == "above" else "回调"
                factors = (1.05, 1.10, 1.20) if direction_value == "above" else (0.95, 0.90, 0.80)
                percentages = (5, 10, 20)
                for percentage, factor in zip(percentages, factors):
                    threshold_text = format_threshold(current_price * factor)
                    prompt = f"{symbol} {direction_label} ${threshold_text} 提醒我"
                    quick_actions.append({
                        "id": f"alert_{direction_value}_{percentage}",
                        "label": f"✨ {verb} {percentage}% 提醒",
                        "kind": "message",
                        "message": prompt,
                    })
                rows = [
                    f"- 「{action['message']}」 → 较当前价{verb}约 {percentage}%"
                    for action, percentage in zip(quick_actions, percentages)
                ]
                reply = (
                    f"可以设置提醒。你说的“{verb}”没有唯一价格，为避免设错，我先按 {symbol} "
                    f"当前参考价 **${format_threshold(current_price)}** 给出三个触发档位。"
                    "选择后还会出现提醒确认卡，需要你点击「启用提醒」才会开始监控；不会自动交易。\n\n"
                    "**下一步你可以：**\n\n" + "\n".join(rows)
                    + "\n\n也可以直接输入你自己的价格，例如："
                    f"`{symbol} 跌破 0.0024 提醒我`。"
                )
            else:
                reply = (
                    f"我可以为 {symbol} 设置价格提醒，但“回调”不是明确的触发条件，"
                    "而且当前暂时无法取得实时价格。请告诉我具体触发价，例如："
                    f"`{symbol} 跌破 0.0024 提醒我`。提醒只会发送通知，不会自动交易。"
                )

            intent_payload = {
                "intent": "price_alert_clarification",
                "source": "rules",
                "confidence": 1.0,
            }
            await emit("intent", intent=intent_payload)
            await emit("answer_delta", delta=reply)
            meta_obj = {
                "quick_actions": quick_actions,
                "deposit_card": None,
                "intent": intent_payload,
                "swap_intent": None,
                "price_alert_draft": None,
                "analysis_steps": analysis_steps,
                "actions_source": "deterministic",
                "stream_mode": "non_stream",
                "memory_update": memory_update,
            }
            inserted_ids = _storage.append_messages(
                session_id,
                [
                    ("user", message, None),
                    ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
                ],
            )
            return {
                "ok": True,
                "reply": reply,
                "user_id": user_id,
                "session_id": session_id,
                "quick_actions": quick_actions,
                "deposit_card": None,
                "swap_intent": None,
                "price_alert_draft": None,
                "analysis_steps": analysis_steps,
                "stream_mode": "non_stream",
                "memory_update": memory_update,
                "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
            }
        deterministic_swap_control = bool(
            resolved_swap or swap_follow_up in {"quote", "confirm", "cancel"}
        )
        if deterministic_swap_control:
            intent = IntentResult(
                "swap",
                "simple",
                False,
                1.0,
                "确定性交易卡片控制",
                "rules",
            )
        else:
            intent = await asyncio.to_thread(
                classify_trading_intent,
                message,
                history=history,
                use_llm=True,
            )
        await emit("intent", intent=intent.to_dict())

        # 交易控制必须是确定性的。模型只能解释交易，不能声称已经与浏览器钱包通信。
        # 真正的 order / sign / execute 仍只会在前端 Review 卡片的固定按钮中发生。
        if deterministic_swap_control:
            await status("正在准备可核对的交易卡片")
            swap_payload: Optional[Dict[str, Any]] = None
            if resolved_swap:
                swap_payload = dict(resolved_swap)
                swap_payload["auto_preview"] = True
                amount = str(swap_payload.get("amount") or "")
                input_symbol = str(swap_payload.get("input_symbol") or "")
                output_symbol = str(swap_payload.get("output_symbol") or "")
                if swap_follow_up == "confirm":
                    reply = (
                        f"已恢复 {amount} {input_symbol} → {output_symbol} 的交易。"
                        "下方卡片会加载最新 Jupiter 报价；当前尚未向钱包发送签名请求。"
                        "请核对金额、mint、预计到账、滑点和费用后，点击卡片中的「确认交易」，"
                        "届时当前 Solana 钱包才会弹出签名确认。"
                    )
                else:
                    reply = (
                        f"已准备 {amount} {input_symbol} → {output_symbol} 的交易卡片。"
                        "下方会加载 Jupiter 实时报价；当前尚未向钱包发送签名请求。"
                        "核对金额、mint、预计到账、滑点和费用后，再点击卡片中的「确认交易」。"
                    )
            elif swap_follow_up == "cancel":
                reply = "已取消当前聊天中的待确认交易；没有生成订单，也没有向钱包发送签名请求。"
            else:
                reply = (
                    "当前会话里没有可恢复的待确认交易。请先输入完整交易指令；"
                    "非核心资产请从资产发现页选择，或在指令中附上完整 mint。"
                )
            await emit("answer_delta", delta=reply)
            meta_obj = {
                "quick_actions": [],
                "deposit_card": None,
                "intent": intent.to_dict(),
                "swap_intent": swap_payload,
                "trade_draft": {
                    "state": "cancelled" if swap_follow_up == "cancel" else "proposed",
                    "intent": resolved_swap,
                    "source": "deterministic_chat_control",
                },
                "analysis_steps": analysis_steps,
                "actions_source": "deterministic",
                "stream_mode": "non_stream",
                "memory_update": memory_update,
                "context_usage": {
                    "budget": session_context.get("budget"),
                    "total_messages": session_context.get("total_messages"),
                    "recent_messages": session_context.get("recent_messages"),
                    "summarized_messages": session_context.get("summarized_messages"),
                    "recalled_memories": len(memory_context.get("memories") or []),
                    "recalled_events": len(memory_context.get("events") or []),
                },
            }
            inserted_ids = _storage.append_messages(
                session_id,
                [
                    ("user", message, None),
                    ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
                ],
            )
            return {
                "ok": True,
                "reply": reply,
                "user_id": user_id,
                "session_id": session_id,
                "quick_actions": [],
                "deposit_card": None,
                "intent": intent.to_dict(),
                "swap_intent": swap_payload,
                "analysis_steps": analysis_steps,
                "stream_mode": "non_stream",
                "memory_update": memory_update,
                "context_usage": meta_obj["context_usage"],
                "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
            }

        await status("已识别需求，正在调用相关链上工具")
        native_stream_parts: List[str] = []
        stream_mode = "non_stream"
        try:
            assistant = create_trading_assistant(
                use_reasoning=intent.use_reasoning,
                intent=intent,
            )
            if system_prompt_extra:
                assistant._agent.system_prompt = (assistant._agent.system_prompt or "") + "\n\n" + system_prompt_extra
            if on_event is not None and callable(getattr(assistant, "run_stream", None)):
                stream_mode = "provider_native"
                loop = asyncio.get_running_loop()
                stream_started = False
                reported_tools: set[str] = set()

                def run_on_loop(coro: Any) -> None:
                    future = asyncio.run_coroutine_threadsafe(coro, loop)
                    future.result(timeout=10)

                def on_token(delta: str) -> None:
                    nonlocal stream_started
                    if not delta or (cancel_check and cancel_check()):
                        return
                    if not stream_started:
                        stream_started = True
                        run_on_loop(status("正在生成回答"))
                    native_stream_parts.append(delta)
                    run_on_loop(emit("answer_delta", delta=delta))

                def on_tool_call(name: str) -> None:
                    if not name or name in reported_tools or (cancel_check and cancel_check()):
                        return
                    reported_tools.add(name)
                    label = _TOOL_PROGRESS_LABELS.get(name, "正在读取所需链上数据")
                    run_on_loop(status(label))

                reply_raw = await asyncio.to_thread(
                    assistant.run_stream,
                    messages,
                    on_token=on_token,
                    on_tool_call=on_tool_call,
                    cancel_check=cancel_check,
                )
            else:
                reply_raw = await asyncio.to_thread(
                    assistant.run,
                    messages,
                    cancel_check=cancel_check,
                )
        except Exception as exc:
            raise RuntimeError(_friendly_llm_error(exc)) from exc

        # 生成对当前回答真正有用的下一步行动项。
        reply_preview, _, _ = await asyncio.to_thread(
            resolve_follow_up_actions,
            user_message=message,
            assistant_reply_raw=reply_raw,
            history=history,
            use_llm=False,
        )
        if on_event is not None and not native_stream_parts and reply_preview:
            # 只用于不支持流接口的自定义 Agent 兼容路径；正式 TradingAgent 不走这里。
            stream_mode = "compatibility_fallback"
            await status("正在生成回答")
            await emit("answer_delta", delta=reply_preview)

        await status("正在验证与当前结果相关的下一步")
        reply = reply_preview
        preview_ui = compute_trading_chat_ui(profile, message, assistant_reply=reply_raw)
        quick_actions = build_safe_follow_up_actions(
            user_message=message,
            assistant_reply=reply,
            profile=profile,
            swap_intent=preview_ui.get("swap_intent"),
        )
        actions_source = "deterministic"
        ui = compute_trading_chat_ui(
            profile,
            message,
            assistant_reply=reply_raw,
            quick_actions=quick_actions,
        )
        meta_obj = {
            "quick_actions": ui.get("quick_actions") or quick_actions or [],
            "deposit_card": ui.get("deposit_card"),
            "intent": intent.to_dict(),
            "swap_intent": ui.get("swap_intent"),
            "analysis_steps": analysis_steps,
            "actions_source": actions_source,
            "stream_mode": stream_mode,
            "memory_update": memory_update,
            "context_usage": {
                "budget": session_context.get("budget"),
                "total_messages": session_context.get("total_messages"),
                "recent_messages": session_context.get("recent_messages"),
                "summarized_messages": session_context.get("summarized_messages"),
                "recalled_memories": len(memory_context.get("memories") or []),
                "recalled_events": len(memory_context.get("events") or []),
            },
        }
        assistant_meta = json.dumps(meta_obj, ensure_ascii=False)
        inserted_ids = _storage.append_messages(
            session_id,
            [("user", message, None), ("assistant", reply, assistant_meta)],
        )
        return {
            "ok": True,
            "reply": reply,
            "user_id": user_id,
            "session_id": session_id,
            "quick_actions": meta_obj["quick_actions"],
            "deposit_card": meta_obj["deposit_card"],
            "intent": intent.to_dict(),
            "swap_intent": meta_obj["swap_intent"],
            "analysis_steps": analysis_steps,
            "stream_mode": stream_mode,
            "memory_update": meta_obj["memory_update"],
            "context_usage": meta_obj["context_usage"],
            "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
        }

    @app.post("/trading/chat")
    async def trading_chat():
        """
        交易助手对话：body 为 { "message": "...", "user_id"?, "session_id"? }。
        无 session_id 时创建新会话并返回 session_id；有则续写同一会话（多轮上下文）。
        """
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
        except Exception:
            body = {}
        user_id, err = require_auth_user(req.headers, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        body_uid = str(body.get("user_id") or "").strip() if isinstance(body, dict) else ""
        if body_uid and body_uid != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "user_id 与登录凭证不一致"})
        message = (body.get("message") or "").strip()
        if not message:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "缺少 message"},
            )
        if os.getenv("TRADING_REQUIRE_WALLET", "").lower() in ("1", "true", "yes"):
            prof = profile_store.get(user_id)
            if not prof or not (prof.wallet_connections or []):
                return JSONResponse(
                    status_code=401,
                    content={"ok": False, "error": "请先连接钱包后再提问"},
                )
        session_id_in = (body.get("session_id") or "").strip()
        created_session = False
        session_id: str
        if session_id_in:
            owner = _storage.get_session_owner(session_id_in)
            if owner is None:
                return JSONResponse(status_code=404, content={"ok": False, "error": "会话不存在"})
            if owner != user_id:
                return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})
            session_id = session_id_in
        else:
            session_id = str(uuid.uuid4())
            _storage.create_session(session_id, user_id, title=message[:120])
            created_session = True

        try:
            result = await _execute_chat_turn(
                user_id=user_id,
                message=message,
                session_id=session_id,
            )
        except Exception as exc:
            if created_session:
                _storage.delete_session_if_empty(session_id, user_id)
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": _friendly_llm_error(exc)},
            )
        return JSONResponse(content=result)

    @app.post("/trading/chat/stream")
    async def trading_chat_stream():
        """NDJSON 流：输出脱敏执行状态、答案增量和最终结构化结果。"""
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
        except Exception:
            body = {}
        user_id, err = require_auth_user(req.headers, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        body_uid = str(body.get("user_id") or "").strip() if isinstance(body, dict) else ""
        if body_uid and body_uid != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "user_id 与登录凭证不一致"})
        message = str(body.get("message") or "").strip()
        if not message:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 message"})
        if os.getenv("TRADING_REQUIRE_WALLET", "").lower() in ("1", "true", "yes"):
            prof = profile_store.get(user_id)
            if not prof or not (prof.wallet_connections or []):
                return JSONResponse(status_code=401, content={"ok": False, "error": "请先连接钱包后再提问"})

        session_id_in = str(body.get("session_id") or "").strip()
        created_session = False
        if session_id_in:
            owner = _storage.get_session_owner(session_id_in)
            if owner is None:
                return JSONResponse(status_code=404, content={"ok": False, "error": "会话不存在"})
            if owner != user_id:
                return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})
            session_id = session_id_in
        else:
            session_id = str(uuid.uuid4())
            _storage.create_session(session_id, user_id, title=message[:120])
            created_session = True

        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        cancelled = threading.Event()

        async def enqueue(event: Dict[str, Any]) -> None:
            await queue.put(event)

        async def run_turn() -> None:
            try:
                result = await _execute_chat_turn(
                    user_id=user_id,
                    message=message,
                    session_id=session_id,
                    on_event=enqueue,
                    cancel_check=cancelled.is_set,
                )
                await queue.put({"type": "done", "response": result})
            except Exception as exc:
                await queue.put({"type": "error", "error": _friendly_llm_error(exc)})
            finally:
                if created_session:
                    _storage.delete_session_if_empty(session_id, user_id)

        async def event_stream():
            task = asyncio.create_task(run_turn())
            try:
                while True:
                    event = await queue.get()
                    yield json.dumps(event, ensure_ascii=False) + "\n"
                    if event.get("type") in ("done", "error"):
                        break
            finally:
                cancelled.set()
                if not task.done():
                    task.cancel()

        return StreamingResponse(
            event_stream(),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/trading/chat/trade-status")
    async def trading_chat_trade_status():
        """
        Phase 1.5：将会话内兑换状态（pending/success/failed）写入当前 chat session。
        body: { session_id, status, amount?, input_symbol?, output_symbol?, signature?, error? }
        """
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
        except Exception:
            body = {}
        user_id, err = require_auth_user(req.headers, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        session_id = str(body.get("session_id") or "").strip()
        status = str(body.get("status") or "").strip().lower()
        if not session_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 session_id"})
        if status not in ("pending", "success", "failed"):
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "status 须为 pending / success / failed"},
            )
        owner = _storage.get_session_owner(session_id)
        if owner is None:
            return JSONResponse(status_code=404, content={"ok": False, "error": "会话不存在"})
        if owner != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})

        amount = str(body.get("amount") or "").strip()
        input_symbol = str(body.get("input_symbol") or "SOL").strip().upper() or "SOL"
        output_symbol = str(body.get("output_symbol") or "USDC").strip().upper() or "USDC"
        signature = str(body.get("signature") or "").strip() or None
        error_msg = str(body.get("error") or "").strip() or None
        if status == "success":
            if not signature:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "success 状态必须包含链上交易签名"},
                )
            verified_trade = trade_intents.get_confirmed_by_signature(signature, user_id)
            if not verified_trade:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "服务端未确认该交易成功，不能写入 success 状态"},
                )
            _storage.record_trade_attribution(
                signature=signature,
                user_id=user_id,
                wallet_address=str(verified_trade.get("wallet_address") or ""),
                source="noa_assisted",
                session_id=session_id,
                request_id=str(verified_trade.get("request_id") or "") or None,
                input_mint=str(verified_trade.get("input_mint") or "") or None,
                output_mint=str(verified_trade.get("output_mint") or "") or None,
                input_symbol=input_symbol,
                output_symbol=output_symbol,
                input_amount=amount or str(verified_trade.get("amount") or "") or None,
            )
        explorer_url = f"https://solscan.io/tx/{signature}" if signature else None

        trade_status = {
            "status": status,
            "action": "swap",
            "input_symbol": input_symbol,
            "output_symbol": output_symbol,
            "amount": amount,
            "signature": signature,
            "explorer_url": explorer_url,
            "error": error_msg,
        }
        pair = f"{amount} {input_symbol} → {output_symbol}".strip() if amount else f"{input_symbol} → {output_symbol}"
        if status == "pending":
            content = f"兑换进行中：{pair}。请在钱包中确认签名。"
        elif status == "success":
            content = f"兑换已提交：{pair}。" + (f" Tx: {signature}" if signature else "")
        else:
            content = f"兑换失败：{pair}。" + (f" {error_msg}" if error_msg else "")

        meta_obj = {"trade_status": trade_status}
        _storage.append_messages(
            session_id,
            [("assistant", content, json.dumps(meta_obj, ensure_ascii=False))],
        )
        await asyncio.to_thread(
            memory_service.record_trade_event,
            user_id,
            session_id=session_id,
            trade_status=trade_status,
        )
        return JSONResponse(
            content={
                "ok": True,
                "session_id": session_id,
                "trade_status": trade_status,
                "reply": content,
            }
        )

    @app.post("/trading/chat/post-swap-suggestions")
    async def trading_chat_post_swap_suggestions():
        """
        兑换成功后：LLM（失败则规则）生成回答内的可点击行动列表，并写入助手气泡。
        body: { session_id?, amount, input_symbol, output_symbol, output_amount?, signature? }
        """
        req = _current_request.get()
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
        except Exception:
            body = {}
        user_id, err = require_auth_user(req.headers, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})

        amount = str(body.get("amount") or "").strip()
        input_symbol = str(body.get("input_symbol") or "").strip().upper()
        output_symbol = str(body.get("output_symbol") or "").strip().upper()
        output_amount = str(body.get("output_amount") or "").strip()
        signature = str(body.get("signature") or "").strip() or None
        session_id = str(body.get("session_id") or "").strip()

        if not input_symbol or not output_symbol:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 input_symbol/output_symbol"})

        if session_id:
            owner = _storage.get_session_owner(session_id)
            if owner is None:
                return JSONResponse(status_code=404, content={"ok": False, "error": "会话不存在"})
            if owner != user_id:
                return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})

        result = generate_post_swap_suggestions(
            amount=amount,
            input_symbol=input_symbol,
            output_symbol=output_symbol,
            output_amount=output_amount,
            use_llm=True,
        )
        reply = str(result.get("reply") or "")
        suggestions = list(result.get("suggestions") or [])
        explorer = f"https://solscan.io/tx/{signature}" if signature else None
        if explorer and "Solscan" not in reply:
            reply = f"{reply}\n\n[在 Solscan 查看交易]({explorer})"

        meta_obj = {"quick_actions": suggestions, "follow_up": True}
        if session_id:
            _storage.append_messages(
                session_id,
                [("assistant", reply, json.dumps(meta_obj, ensure_ascii=False))],
            )

        return JSONResponse(
            content={
                "ok": True,
                "session_id": session_id or None,
                "reply": reply,
                "suggestions": suggestions,
                "source": result.get("source"),
            }
        )

    @app.get("/wallet/portfolio")
    async def wallet_portfolio(
        user_id: str | None = Query(None, description="用户 ID"),
        refresh: bool = Query(True, description="为 true 时实时 RPC 拉取并回写画像快照"),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """按 user_id 返回资产组合；refresh=true 时与 link 类似拉链上并更新快照。"""
        req = _current_request.get()
        auth_uid, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if user_id and user_id.strip() and user_id.strip() != auth_uid:
            return JSONResponse(status_code=403, content={"ok": False, "error": "user_id 与登录凭证不一致"})
        uid = (user_id or x_user_id or auth_uid or "").strip()
        if not uid:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 user_id"})
        p = profile_store.get(uid)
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
                    "from_cache": True,
                }
            )
        conns = _connections_from_profile_rows(list(p.wallet_connections))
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
                    "from_cache": True,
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
                    "from_cache": True,
                }
            )
        try:
            registry = create_default_registry()
            agg = registry.fetch_all_chains(conns)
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
                    "from_cache": True,
                }
            )
        snapshot: Dict[str, str] = {}
        for k, bal in agg.by_chain.items():
            snapshot[k] = bal.to_summary()
        pos_snap = _positions_snapshot_from_agg(agg)
        tok_snap = _tokens_snapshot_from_agg(agg)
        now = datetime.now(timezone.utc).isoformat()
        profile_store.update(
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
                "from_cache": False,
            }
        )

    @app.get("/wallet/activities")
    async def wallet_activities(
        user_id: str | None = Query(None, description="用户 ID"),
        limit: int = Query(20, ge=1, le=50, description="返回条数"),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """Phase 2.4：Solana 近期链上活动（签名列表 + 轻量 Swap/Send 分类）。"""
        req = _current_request.get()
        auth_uid, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if user_id and user_id.strip() and user_id.strip() != auth_uid:
            return JSONResponse(status_code=403, content={"ok": False, "error": "user_id 与登录凭证不一致"})
        uid = (user_id or x_user_id or auth_uid or "").strip()
        if not uid:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 user_id"})
        p = profile_store.get(uid)
        connections = list(getattr(p, "wallet_connections", None) or []) if p else []
        address = pick_solana_address(connections, uid)
        if not address:
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "address": None,
                    "activities": [],
                    "analytics": calculate_portfolio_analytics([], []),
                    "error": "未绑定 Solana 地址",
                }
            )
        try:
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
                    min(limit, int(os.getenv("SOLANA_ACTIVITY_ENRICH_LIMIT", "12"))),
                )
            except ValueError:
                enrich_limit = min(limit, 12)
            try:
                enrich_workers = max(
                    1,
                    min(8, int(os.getenv("SOLANA_ACTIVITY_ENRICH_WORKERS", "4"))),
                )
            except ValueError:
                enrich_workers = 4
            # getTransaction enrichment is blocking I/O. Keep it off the event
            # loop and bound the work so a slow RPC cannot leave the UI spinning.
            activities = await asyncio.wait_for(
                asyncio.to_thread(
                    fetch_solana_activities,
                    address,
                    rpc=_solana_rpc,
                    limit=limit,
                    enrich_limit=enrich_limit,
                    enrich_workers=enrich_workers,
                    token_symbols=token_symbols,
                    deadline_seconds=14,
                ),
                timeout=18,
            )
            signatures = [str(row.get("signature") or "") for row in activities]
            attributions = _storage.get_trade_attributions(uid, signatures)
            for row in activities:
                signature = str(row.get("signature") or "")
                attribution = attributions.get(signature)
                if not attribution and row.get("status") == "Success":
                    verified = trade_intents.get_confirmed_by_signature(signature, uid)
                    if verified:
                        _storage.record_trade_attribution(
                            signature=signature,
                            user_id=uid,
                            wallet_address=str(verified.get("wallet_address") or address),
                            source="noa_assisted",
                            request_id=str(verified.get("request_id") or "") or None,
                            input_mint=str(verified.get("input_mint") or "") or None,
                            output_mint=str(verified.get("output_mint") or "") or None,
                            input_amount=str(verified.get("amount") or "") or None,
                        )
                        attribution = {"source": "noa_assisted"}
                if attribution:
                    row["source"] = "noa_assisted"
                    row["source_label"] = "Noa 辅助"
                else:
                    deltas = row.get("asset_deltas") or []
                    has_spend = any(float(delta.get("amount") or 0) < 0 for delta in deltas)
                    has_receive = any(float(delta.get("amount") or 0) > 0 for delta in deltas)
                    if has_receive and not has_spend and row.get("type") != "Swap":
                        row["source"] = "imported"
                        row["source_label"] = "外部转入"
                    else:
                        row["source"] = "external"
                        row["source_label"] = "外部操作"

            portfolio_rows: List[Dict[str, Any]] = []
            token_snapshot = getattr(p, "wallet_tokens_snapshot", None) or {}
            for rows in token_snapshot.values():
                if isinstance(rows, list):
                    portfolio_rows.extend(row for row in rows if isinstance(row, dict))
            analytics = calculate_portfolio_analytics(portfolio_rows, activities)
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "address": address,
                    "activities": activities,
                    "analytics": analytics,
                }
            )
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={
                    "ok": False,
                    "user_id": uid,
                    "address": address,
                    "error": "Solana 活动同步超时，请稍后重试",
                },
            )
        except Exception as e:
            return JSONResponse(
                status_code=502,
                content={"ok": False, "user_id": uid, "address": address, "error": str(e)},
            )

    @app.get("/prompts/recommended")
    async def prompts_recommended(
        user_id: str | None = Query(None),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """四条个性化推荐：规则候选 + LLM 排序改写 + 持久化缓存/冷却。"""
        uid = (user_id or x_user_id or "").strip() or None
        if not uid:
            prompts = get_recommended_prompts()[:4]
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": None,
                    "prompts": prompts,
                    "source": "static",
                    "cache_hit": False,
                }
            )

        req = _current_request.get()
        auth_uid, auth_error = require_auth_user(req.headers if req else None, auth_store)
        if auth_error:
            return JSONResponse(status_code=401, content={"ok": False, "error": auth_error})
        if auth_uid != uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "user_id 与登录凭证不一致"},
            )

        profile = profile_store.get(uid)
        connected = bool(profile and (profile.wallet_connections or []))
        balance_summary = profile.wallet_summary_only() if profile else ""
        token_snapshot = getattr(profile, "wallet_tokens_snapshot", None) or {}
        memories = await asyncio.to_thread(_storage.list_memories, uid, limit=20)
        events = await asyncio.to_thread(
            _storage.list_memory_events,
            uid,
            namespace="trading",
            limit=12,
        )
        recent_messages = await asyncio.to_thread(
            _storage.list_recent_user_messages,
            uid,
            40,
        )
        context_hash = recommendation_context_hash(
            wallet_tokens_snapshot=token_snapshot,
            memories=memories,
            events=events,
            recent_user_messages=recent_messages,
        )
        cached = await asyncio.to_thread(
            _storage.get_prompt_recommendation_cache,
            uid,
            context_hash,
        )
        if cached and isinstance(cached.get("prompts"), list):
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": uid,
                    "prompts": cached["prompts"],
                    "source": cached.get("source") or "cache",
                    "cache_hit": True,
                    "generated_at": cached.get("created_at"),
                }
            )

        now = datetime.now(timezone.utc)
        cooldown_hours = max(
            1,
            min(int(os.getenv("RECOMMENDED_PROMPTS_COOLDOWN_HOURS", "24")), 168),
        )
        recently_shown = await asyncio.to_thread(
            _storage.list_recent_prompt_ids,
            uid,
            (now - timedelta(hours=cooldown_hours)).isoformat(),
        )
        use_llm = os.getenv("RECOMMENDED_PROMPTS_LLM_ENABLED", "1").lower() not in (
            "0",
            "false",
            "no",
        )
        result = await asyncio.to_thread(
            generate_personalized_recommendations,
            connected=connected,
            balance_summary=balance_summary,
            wallet_tokens_snapshot=token_snapshot,
            memories=memories,
            events=events,
            recent_user_messages=recent_messages,
            recently_shown_ids=recently_shown,
            limit=4,
            use_llm=use_llm,
        )
        prompts = list(result.get("prompts") or [])
        cache_seconds = max(
            60,
            min(int(os.getenv("RECOMMENDED_PROMPTS_CACHE_SECONDS", "1800")), 86_400),
        )
        expires_at = now + timedelta(seconds=cache_seconds)
        await asyncio.to_thread(
            _storage.set_prompt_recommendation_cache,
            uid,
            context_hash,
            prompts,
            source=str(result.get("source") or "rules"),
            created_at=now.isoformat(),
            expires_at=expires_at.isoformat(),
        )
        await asyncio.to_thread(
            _storage.record_prompt_impressions,
            uid,
            [str(row.get("id") or "") for row in prompts],
            shown_at=now.isoformat(),
        )
        return JSONResponse(
            content={
                "ok": True,
                "user_id": uid,
                "prompts": prompts,
                "source": result.get("source") or "rules",
                "cache_hit": False,
                "generated_at": now.isoformat(),
                "candidate_count": result.get("candidate_count"),
                "cooldown_relaxed": result.get("cooldown_relaxed", False),
            }
        )

    @app.get("/user/context")
    async def user_context(user_id: str):
        """供首页/推荐：是否已连接钱包、connections、余额摘要。"""
        if not user_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 user_id"})
        p = profile_store.get(user_id)
        if not p:
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": user_id,
                    "connected": False,
                    "wallet_connections": [],
                    "balance_summary": None,
                    "synced_at": None,
                }
            )
        wc = p.wallet_connections or []
        return JSONResponse(
            content={
                "ok": True,
                "user_id": user_id,
                "connected": len(wc) > 0,
                "wallet_connections": wc,
                "balance_summary": p.wallet_summary_only() or None,
                "synced_at": p.wallet_synced_at or None,
            }
        )

    @app.get("/memory")
    async def memory_list(
        namespace: str | None = Query(None),
        memory_type: str | None = Query(None),
        status: str = Query("active"),
        limit: int = Query(100, ge=1, le=500),
    ):
        """List only the authenticated wallet owner's long-term memories."""
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        rows = _storage.list_memories(
            user_id,
            namespace=(namespace or "").strip() or None,
            memory_type=(memory_type or "").strip() or None,
            status=(status or "active").strip(),
            limit=limit,
        )
        return JSONResponse(
            content={"ok": True, "memories": [public_memory_item(row) for row in rows]}
        )

    @app.post("/memory")
    async def memory_create():
        """Persist a user-confirmed memory candidate; identity comes from the signed session."""
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        raw_candidates = body.get("candidates") if isinstance(body.get("candidates"), list) else None
        if raw_candidates is None:
            candidate = body.get("candidate") if isinstance(body.get("candidate"), dict) else body
            raw_candidates = [candidate]
        candidates = [candidate for candidate in raw_candidates if isinstance(candidate, dict)]
        if not candidates:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少记忆候选内容"})
        session_id = str(body.get("session_id") or "").strip() or None
        source_message_id_raw = body.get("source_message_id")
        try:
            source_message_id = int(source_message_id_raw) if source_message_id_raw is not None else None
        except (TypeError, ValueError):
            return JSONResponse(status_code=400, content={"ok": False, "error": "source_message_id 无效"})
        if session_id:
            owner = _storage.get_session_owner(session_id)
            if owner != user_id:
                return JSONResponse(status_code=403, content={"ok": False, "error": "无权关联该会话"})
            if source_message_id is not None and not _storage.get_message(session_id, source_message_id):
                return JSONResponse(status_code=404, content={"ok": False, "error": "来源消息不存在"})
        try:
            candidates = [memory_service.validate_candidate(candidate) for candidate in candidates]
            items = []
            for candidate in candidates:
                item = await asyncio.to_thread(
                    memory_service.store_candidate,
                    user_id,
                    candidate,
                    session_id=session_id,
                    source_message_id=source_message_id,
                )
                items.append(item)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
        memory_update_payload = {
            "action": "stored",
            "title": "已记住",
            "items": items,
            "can_undo": True,
        }
        if session_id and source_message_id is not None:
            _storage.update_message_meta(
                session_id,
                source_message_id,
                {"memory_update": memory_update_payload},
            )
        return JSONResponse(
            content={
                "ok": True,
                "memory": items[0] if len(items) == 1 else None,
                "memories": items,
                "memory_update": memory_update_payload,
            }
        )

    @app.post("/memory/forget")
    async def memory_forget_many():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        namespace = str(body.get("namespace") or "").strip() or None
        query = str(body.get("query") or "").strip() or None
        memory_ids = [str(value).strip() for value in (body.get("memory_ids") or []) if str(value).strip()]
        session_id = str(body.get("session_id") or "").strip() or None
        source_message_id_raw = body.get("source_message_id")
        try:
            source_message_id = int(source_message_id_raw) if source_message_id_raw is not None else None
        except (TypeError, ValueError):
            return JSONResponse(status_code=400, content={"ok": False, "error": "source_message_id 无效"})
        if session_id and _storage.get_session_owner(session_id) != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权关联该会话"})
        if not namespace and not query and not memory_ids and not bool(body.get("all")):
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少删除范围"})
        if memory_ids:
            count = sum(1 for memory_id in memory_ids if _storage.forget_memory(user_id, memory_id))
        else:
            count = _storage.forget_memories(user_id, namespace=namespace, query=query)
        memory_update_payload = {
            "action": "forgotten",
            "title": "已撤销这次记忆" if memory_ids else "已忘记",
            "items": [],
            "count": count,
        }
        if session_id and source_message_id is not None:
            _storage.update_message_meta(
                session_id,
                source_message_id,
                {"memory_update": memory_update_payload},
            )
        return JSONResponse(
            content={"ok": True, "forgotten": count, "memory_update": memory_update_payload}
        )

    @app.post("/memory/proposal-dismiss")
    async def memory_proposal_dismiss():
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        session_id = str(body.get("session_id") or "").strip()
        source_message_id_raw = body.get("source_message_id")
        if not session_id or source_message_id_raw is None:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少来源会话或消息"})
        try:
            source_message_id = int(source_message_id_raw)
        except (TypeError, ValueError):
            return JSONResponse(status_code=400, content={"ok": False, "error": "source_message_id 无效"})
        if _storage.get_session_owner(session_id) != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权关联该会话"})
        memory_update_payload = {
            "action": "rejected",
            "title": "仅本次使用，未保存长期记忆",
            "items": [],
        }
        updated = _storage.update_message_meta(
            session_id,
            source_message_id,
            {"memory_update": memory_update_payload},
        )
        if not updated:
            return JSONResponse(status_code=404, content={"ok": False, "error": "来源消息不存在"})
        return JSONResponse(content={"ok": True, "memory_update": memory_update_payload})

    @app.get("/memory/context-preview")
    async def memory_context_preview(
        q: str = Query(""),
        token_budget: int = Query(2_000, ge=256, le=16_000),
    ):
        """Explain which memories would be recalled, without exposing another wallet's data."""
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        recalled = await asyncio.to_thread(
            memory_service.build_context,
            user_id,
            q,
            token_budget=token_budget,
        )
        return JSONResponse(
            content={
                "ok": True,
                "memories": [public_memory_item(item) for item in recalled.get("memories") or []],
                "events": recalled.get("events") or [],
                "estimated_tokens": recalled.get("estimated_tokens") or 0,
                "prompt": recalled.get("prompt") or "",
            }
        )

    @app.patch("/memory/{memory_id}")
    async def memory_update(memory_id: str):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        try:
            body = await req.json() if req is not None else {}
        except Exception:
            body = {}
        content = body.get("content")
        if content is not None and memory_service.contains_sensitive_material(str(content)):
            return JSONResponse(status_code=400, content={"ok": False, "error": "不能保存敏感钱包信息"})
        if content is not None and not str(content).strip():
            return JSONResponse(status_code=400, content={"ok": False, "error": "记忆内容不能为空"})
        importance = None
        if body.get("importance") is not None:
            try:
                importance = float(body["importance"])
            except (TypeError, ValueError):
                return JSONResponse(status_code=400, content={"ok": False, "error": "importance 必须是数字"})
            if not 0 <= importance <= 1:
                return JSONResponse(status_code=400, content={"ok": False, "error": "importance 必须在 0 到 1 之间"})
        item = _storage.update_memory(
            user_id,
            memory_id,
            content=str(content).strip() if content is not None else None,
            structured_value=body.get("structured_value") if isinstance(body.get("structured_value"), dict) else None,
            importance=importance,
            expires_at=str(body.get("expires_at")) if body.get("expires_at") is not None else None,
        )
        if not item:
            return JSONResponse(status_code=404, content={"ok": False, "error": "记忆不存在"})
        return JSONResponse(content={"ok": True, "memory": public_memory_item(item)})

    @app.delete("/memory/{memory_id}")
    async def memory_delete(memory_id: str):
        req = _current_request.get()
        user_id, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        deleted = _storage.forget_memory(user_id, memory_id)
        if not deleted:
            return JSONResponse(status_code=404, content={"ok": False, "error": "记忆不存在"})
        return JSONResponse(content={"ok": True, "deleted": True, "memory_id": memory_id})

    @app.get("/chat/sessions")
    async def chat_sessions_list(user_id: str, limit: int = 50):
        req = _current_request.get()
        auth_uid, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not user_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 user_id"})
        if user_id.strip() != auth_uid:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该用户会话"})
        rows = _storage.list_sessions(user_id, min(limit, 200))
        return JSONResponse(content={"ok": True, "user_id": user_id, "sessions": rows})

    @app.get("/chat/sessions/{session_id}")
    async def chat_session_detail(session_id: str, user_id: str):
        req = _current_request.get()
        auth_uid, err = require_auth_user(req.headers if req else None, auth_store)
        if err:
            return JSONResponse(status_code=401, content={"ok": False, "error": err})
        if not user_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 user_id"})
        if user_id.strip() != auth_uid:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})
        owner = _storage.get_session_owner(session_id)
        if owner is None:
            return JSONResponse(status_code=404, content={"ok": False, "error": "会话不存在"})
        if owner != user_id:
            return JSONResponse(status_code=403, content={"ok": False, "error": "无权访问该会话"})
        profile = profile_store.get(user_id)
        wallet_asset_refs = asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        msgs = hydrate_legacy_swap_intents(
            _storage.list_messages(session_id),
            asset_refs=wallet_asset_refs,
        )
        return JSONResponse(
            content={"ok": True, "session_id": session_id, "user_id": user_id, "messages": msgs}
        )

    @app.get("/health")
    async def health():
        payload: Dict[str, Any] = {
            "status": "ok",
            "solana_trading_enabled": solana_trading.trading_enabled,
            "swap_api": "jupiter-v2",
        }
        if _llm_probe_error:
            payload["llm_ok"] = False
            payload["llm_error"] = _llm_probe_error
        else:
            payload["llm_ok"] = True
        return payload

    return app
