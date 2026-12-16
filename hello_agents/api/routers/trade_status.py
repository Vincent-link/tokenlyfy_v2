"""Noa trade status responsibilities."""

from __future__ import annotations
import asyncio
import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
import hello_agents.api.memory_service as memory_service_module
import hello_agents.api.post_swap_suggestions as post_swap_suggestions_module
import hello_agents.api.services.wallet as wallet_service
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import (
    PostSwapSuggestionsRequest,
    TradeStatusRequest,
    json_body_openapi,
)
from hello_agents.api.services.auth import authenticate_request

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _storage = services.storage
    auth_store = services.auth_store
    memory_service = services.memory_service
    trade_intents = services.trade_intents

    @app.post(
        "/trading/chat/trade-status",
        openapi_extra=json_body_openapi(TradeStatusRequest),
    )
    async def trading_chat_trade_status(req: Request):
        """
        Phase 1.5：将会话内兑换状态（pending/success/failed）写入当前 chat session。
        客户端自由文本 error 不属于可信状态，服务端只接受枚举 error_code + stage，
        并优先使用当前登录钱包名下的交易意图状态。
        """
        if req is None:
            return JSONResponse(
                status_code=500,
                content={"ok": False, "error": "missing request context"},
            )
        try:
            body = await req.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "请求格式无效"}
            )
        auth_session, auth_error = await authenticate_request(req.headers, auth_store)
        if auth_error is not None:
            return auth_error
        user_id = auth_session["user_id"]
        session_id = str(body.get("session_id") or "").strip()
        status = str(body.get("status") or "").strip().lower()
        if not session_id:
            return JSONResponse(
                status_code=400, content={"ok": False, "error": "缺少 session_id"}
            )
        if status not in ("pending", "success", "failed"):
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "error": "status 须为 pending / success / failed",
                },
            )
        owner = await asyncio.to_thread(_storage.get_session_owner, session_id)
        if owner is None:
            return JSONResponse(
                status_code=404, content={"ok": False, "error": "会话不存在"}
            )
        if owner != user_id:
            return JSONResponse(
                status_code=403, content={"ok": False, "error": "无权访问该会话"}
            )

        raw_request_id = str(body.get("request_id") or "").strip()
        request_id = memory_service_module.sanitize_trade_status_event(
            {"request_id": raw_request_id}
        ).get("request_id")
        if raw_request_id and not request_id:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "request_id 格式无效"},
            )

        wallet_address = str(auth_session.get("address") or "").strip()
        canonical_intent = (
            await asyncio.to_thread(trade_intents.get_owned, request_id, user_id, wallet_address)
            if request_id
            else None
        )
        if request_id and canonical_intent is None:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": "request_id 无效或不属于当前钱包"},
            )

        amount = str(body.get("amount") or "").strip()
        input_symbol = str(body.get("input_symbol") or "SOL").strip().upper() or "SOL"
        output_symbol = (
            str(body.get("output_symbol") or "USDC").strip().upper() or "USDC"
        )
        signature = None
        error_code = None
        stage = str(body.get("stage") or "").strip().lower() or None
        if canonical_intent:
            input_symbol = str(
                canonical_intent.get("input_symbol") or input_symbol
            ).upper()
            output_symbol = str(
                canonical_intent.get("output_symbol") or output_symbol
            ).upper()
            amount = wallet_service._atomic_amount_text(
                canonical_intent.get("amount"),
                canonical_intent.get("input_decimals"),
            )
            signature = str(canonical_intent.get("signature") or "").strip() or None

        intent_state = str((canonical_intent or {}).get("state") or "").lower()
        if intent_state == "expired":
            status = "failed"
            error_code = (
                "TRANSACTION_EXPIRED"
                if canonical_intent.get("error_code") == "transaction_expired"
                else "ORDER_EXPIRED"
            )
            stage = "confirm" if error_code == "TRANSACTION_EXPIRED" else "prepare"
        if status == "pending":
            if intent_state == "confirmed":
                status, stage = "success", "confirm"
            elif intent_state == "failed":
                status, stage = "failed", "confirm"
            elif intent_state in {"submitting", "submitted", "unknown"}:
                stage = (
                    "reconcile"
                    if intent_state == "unknown"
                    else "confirm"
                    if intent_state == "submitted"
                    else "submit"
                )
                if intent_state == "unknown":
                    error_code = "EXECUTION_STATUS_UNKNOWN"
        if status == "failed":
            if intent_state == "confirmed":
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "error": "该交易已确认，不能写入 failed 状态",
                    },
                )
            intent_code = memory_service_module.normalise_trade_status_error_code(
                (canonical_intent or {}).get("error_code")
            )
            client_code = memory_service_module.normalise_trade_status_error_code(
                body.get("error_code")
            )
            if client_code == "TRANSACTION_EXPIRED":
                client_code = (
                    None  # Only canonical finalized expiry can assert this outcome.
                )
            if intent_state in {"submitting", "submitted", "unknown"}:
                status = "pending"
                error_code = "EXECUTION_STATUS_UNKNOWN"
                stage = "reconcile"
            elif intent_state == "failed":
                error_code = intent_code or "CHAIN_TRANSACTION_FAILED"
                stage = stage or "confirm"
            elif intent_state != "expired":
                error_code = client_code or "TRADE_FAILED"
                stage = stage or "unknown"
        if status == "success":
            submitted_signature = (
                signature if intent_state == "confirmed" else None
            ) or str(body.get("signature") or "").strip()
            if not submitted_signature:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "success 状态必须包含链上交易签名"},
                )
            verified_trade = await asyncio.to_thread(
                trade_intents.get_confirmed_by_signature,
                submitted_signature,
                user_id,
            )
            if not verified_trade:
                return JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": "服务端未确认该交易成功，不能写入 success 状态",
                    },
                )
            if request_id and request_id != str(verified_trade.get("request_id") or ""):
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "request_id 与已确认交易不一致"},
                )
            signature = submitted_signature
            request_id = str(verified_trade.get("request_id") or "").strip() or None
            execute_result = (
                verified_trade.get("execute")
                if isinstance(verified_trade.get("execute"), dict)
                else {}
            )
            input_symbol = str(
                verified_trade.get("input_symbol") or input_symbol
            ).upper()
            output_symbol = str(
                verified_trade.get("output_symbol") or output_symbol
            ).upper()
            canonical_atomic_amount = str(
                execute_result.get("totalInputAmount")
                or verified_trade.get("amount")
                or ""
            )
            amount = wallet_service._atomic_amount_text(
                canonical_atomic_amount,
                verified_trade.get("input_decimals"),
            )
            await asyncio.to_thread(
                _storage.record_trade_attribution,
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
                input_amount=amount or None,
            )

        trade_status = memory_service_module.sanitize_trade_status_event(
            {
                "status": status,
                "stage": stage,
                "input_symbol": input_symbol,
                "output_symbol": output_symbol,
                "amount": amount,
                "signature": signature,
                "error_code": error_code,
                "request_id": request_id,
            }
        )
        amount = str(trade_status.get("amount") or "")
        input_symbol = str(trade_status.get("input_symbol") or "SOL")
        output_symbol = str(trade_status.get("output_symbol") or "USDC")
        error_msg = str(trade_status.get("error") or "").strip() or None
        pair = (
            f"{amount} {input_symbol} → {output_symbol}".strip()
            if amount
            else f"{input_symbol} → {output_symbol}"
        )
        if status == "pending":
            pending_copy = {
                "submit": "正在提交交易，请等待链上结果。",
                "confirm": "交易已提交，正在等待链上确认。",
                "reconcile": "提交结果待核实，请查询交易状态，暂勿重复提交。",
                "prepare": "正在准备交易，请稍候。",
                "quote": "正在获取交易报价，请稍候。",
            }.get(trade_status.get("stage"), "请在钱包中确认签名。")
            content = f"兑换进行中：{pair}。{pending_copy}"
        elif status == "success":
            content = f"兑换已在链上确认：{pair}。" + (
                f" Tx: {signature}" if signature else ""
            )
        elif error_code == "TRANSACTION_EXPIRED":
            content = f"兑换未成交：{pair}。{error_msg}"
        else:
            content = f"兑换失败：{pair}。" + (f" {error_msg}" if error_msg else "")

        if await asyncio.to_thread(_storage.append_trade_status_once, session_id, content, trade_status):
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

    @app.post(
        "/trading/chat/post-swap-suggestions",
        openapi_extra=json_body_openapi(PostSwapSuggestionsRequest),
    )
    async def trading_chat_post_swap_suggestions(req: Request):
        """Generate a receipt follow-up only from a confirmed, wallet-owned intent."""
        if req is None:
            return JSONResponse(status_code=500, content={"ok": False, "error": "missing request context"})
        try:
            body = await req.json()
            if not isinstance(body, dict):
                raise ValueError("invalid body")
        except (ValueError, TypeError):
            return JSONResponse(status_code=400, content={"ok": False, "error": "请求格式无效"})
        auth_session, error = await authenticate_request(req.headers, auth_store)
        if error is not None:
            return error
        user_id = auth_session["user_id"]
        request_id = str(body.get("request_id") or "").strip()
        session_id = str(body.get("session_id") or "").strip()
        if not session_id or not request_id:
            return JSONResponse(status_code=400, content={"ok": False, "error": "缺少 session_id/request_id"})
        owner = await asyncio.to_thread(_storage.get_session_owner, session_id)
        if owner != user_id:
            return JSONResponse(status_code=403 if owner else 404, content={"ok": False, "error": "无权访问该会话或会话不存在"})
        intent = await asyncio.to_thread(trade_intents.get_owned, request_id, user_id, auth_session["address"])
        if not intent:
            return JSONResponse(status_code=400, content={"ok": False, "error": "request_id 无效或不属于当前钱包"})
        if intent.get("state") != "confirmed" or not intent.get("signature"):
            return JSONResponse(status_code=409, content={"ok": False, "error": "交易尚未在链上确认，不能生成成交提示"})
        signature = intent["signature"]
        result = post_swap_suggestions_module.generate_post_swap_suggestions(
            amount=wallet_service._atomic_amount_text(intent.get("amount"), intent.get("input_decimals")),
            input_symbol=str(intent.get("input_symbol") or ""),
            input_mint=str(intent.get("input_mint") or ""),
            output_symbol=str(intent.get("output_symbol") or ""),
            output_mint=str(intent.get("output_mint") or ""),
            # A quote or client/provider estimate is not an actual balance delta.
            # The receipt action looks up the confirmed transaction instead.
            use_llm=False,
        )
        reply = f'{result["reply"]}\n\n[在 Solscan 查看交易](https://solscan.io/tx/{signature})'
        saved = await asyncio.to_thread(
            _storage.append_post_swap_follow_up_once, session_id, request_id,
            reply, list(result.get("suggestions") or []),
        )
        return JSONResponse(content={
            "ok": True, "session_id": session_id, "request_id": request_id,
            "assistant_message_id": saved["id"], "reply": saved["reply"],
            "suggestions": saved["suggestions"], "source": result.get("source"),
        })

    return app
