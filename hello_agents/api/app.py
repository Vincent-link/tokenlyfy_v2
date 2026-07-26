"""
交易助手 HTTP API：钱包连接、对话、会话、用户上下文、资产组合、推荐问题。

运行：uvicorn hello_agents.api.app:create_app --factory --host 0.0.0.0 --port 8000
依赖：pip install fastapi uvicorn
"""

from __future__ import annotations

import json
import os
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from hello_agents.trading import classify_trading_intent, create_trading_assistant
from hello_agents.wallet import ChainId, Connection, create_default_registry, parse_chain_id
from hello_agents.wallet.portfolio_serializers import serialize_portfolio_token_rows

from .recommended_prompts import get_recommended_prompts
from .trading_chat_ui import compute_trading_chat_ui
from .trading_storage import TradingProfileAdapter, TradingStorage
from .wallet_auth import WalletAuthStore, extract_bearer_token, require_auth_user, verify_solana_signature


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


def _trading_system_prompt_extras(profile: Any) -> str:
    """拼接注入交易助手 system 的补充段：余额摘要 + 供 get_balance 使用的 connections JSON。"""
    chunks: List[str] = []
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
            "【界面提示】用户若在网页端已绑定钱包，对话内会显示快捷按钮（如「展示充值二维码」）。"
            "引导充值时请说明可点击该按钮查看服务端登记的收款地址与二维码，不要编造地址。"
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
        from fastapi.responses import JSONResponse
    except ImportError:
        raise ImportError("需要安装 fastapi：pip install fastapi uvicorn")

    app = FastAPI(title="Tokenlyfy Trading API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    _storage = TradingStorage()
    profile_store = TradingProfileAdapter(_storage)
    auth_store = WalletAuthStore(_storage)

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
        addr = (address or "").strip()
        if not addr:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 address"})
        payload = auth_store.create_nonce(addr, origin=origin)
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

    @app.post("/wallet/link")
    async def wallet_link():
        """
        Web3 登录：body 需含 connections、message、signature（Phantom signMessage）。
        校验 ed25519 签名后同步余额并签发 auth_token。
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
        if not message or not signature:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "缺少 message 或 signature，请使用 Phantom 签名登录"},
            )
        primary = connections[0]
        if primary.chain_id != ChainId.SOLANA:
            return JSONResponse(status_code=400, content={"ok": False, "error": "当前仅支持 Solana 签名登录"})
        address = primary.address.strip()
        if not auth_store.validate_signed_message(address, message):
            return JSONResponse(status_code=400, content={"ok": False, "error": "登录消息无效或 nonce 已过期，请重新获取"})
        if not verify_solana_signature(address, message, signature):
            return JSONResponse(status_code=401, content={"ok": False, "error": "签名验证失败，请确认 Phantom 已解锁并使用正确账户"})
        auth_store.consume_nonce(address)
        try:
            user_id = _derive_user_id_from_connections(connections)
        except ValueError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(e)})
        try:
            registry = create_default_registry()
            agg = registry.fetch_all_chains(connections)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})
        snapshot: Dict[str, str] = {}
        for k, bal in agg.by_chain.items():
            snapshot[k] = bal.to_summary()
        pos_snap = _positions_snapshot_from_agg(agg)
        tok_snap = _tokens_snapshot_from_agg(agg)
        conns_dict = [{"chain_id": c.chain_id.value, "address": c.address} for c in connections]
        now = datetime.now(timezone.utc).isoformat()
        profile_store.update(
            user_id,
            wallet_connections=conns_dict,
            wallet_balance_snapshot=snapshot,
            wallet_positions_snapshot=pos_snap,
            wallet_tokens_snapshot=tok_snap,
            wallet_synced_at=now,
        )
        session = auth_store.create_session(user_id, address)
        return JSONResponse(
            content={
                "ok": True,
                "user_id": user_id,
                "auth_token": session["auth_token"],
                "auth_expires_at": session["expires_at"],
                "connections": conns_dict,
                "summary": agg.to_summary(),
                "synced_at": now,
                "by_chain_positions": pos_snap,
                "by_chain_tokens": tok_snap,
            },
        )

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

        history_rows = _storage.list_messages(session_id)
        history = [{"role": m["role"], "content": m["content"]} for m in history_rows]
        _sync_wallet_snapshot_if_empty(profile_store, user_id)
        profile = profile_store.get(user_id)
        system_prompt_extra = _trading_system_prompt_extras(profile) if profile else ""
        messages: List[Dict[str, Any]] = list(history) + [{"role": "user", "content": message}]

        # 意图识别：简单操作走快速模型；持仓/配置/风险/策略等走推理模型
        intent = classify_trading_intent(message, history=history, use_llm=True)
        try:
            assistant = create_trading_assistant(
                use_reasoning=intent.use_reasoning,
                intent=intent,
            )
            if system_prompt_extra:
                assistant._agent.system_prompt = (assistant._agent.system_prompt or "") + "\n\n" + system_prompt_extra
            reply = assistant.run(messages)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})
        ui = compute_trading_chat_ui(profile, message) if profile else {"quick_actions": [], "deposit_card": None}
        meta_obj = {
            "quick_actions": ui.get("quick_actions") or [],
            "deposit_card": ui.get("deposit_card"),
            "intent": intent.to_dict(),
        }
        assistant_meta = json.dumps(meta_obj, ensure_ascii=False) if (
            meta_obj["quick_actions"] or meta_obj["deposit_card"] or meta_obj.get("intent")
        ) else None
        _storage.append_messages(
            session_id,
            [("user", message, None), ("assistant", reply, assistant_meta)],
        )
        return JSONResponse(
            content={
                "ok": True,
                "reply": reply,
                "user_id": user_id,
                "session_id": session_id,
                "quick_actions": meta_obj["quick_actions"],
                "deposit_card": meta_obj["deposit_card"],
                "intent": intent.to_dict(),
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
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})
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

    @app.get("/prompts/recommended")
    async def prompts_recommended(
        user_id: str | None = Query(None),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """推荐问题列表；若带 user_id 则按画像是否已连接/有余额做轻量过滤。"""
        uid = (user_id or x_user_id or "").strip() or None
        connected: Optional[bool] = None
        balance_summary: Optional[str] = None
        if uid:
            pr = profile_store.get(uid)
            connected = bool(pr and (pr.wallet_connections or []))
            if pr:
                balance_summary = pr.wallet_summary_only() or ""
        prompts = get_recommended_prompts(
            connected=connected if uid else None,
            balance_summary=balance_summary if uid else None,
        )
        return JSONResponse(content={"ok": True, "user_id": uid, "prompts": prompts})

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
        msgs = _storage.list_messages(session_id)
        return JSONResponse(
            content={"ok": True, "session_id": session_id, "user_id": user_id, "messages": msgs}
        )

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app
