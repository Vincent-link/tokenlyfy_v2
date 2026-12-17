"""Deterministic responses for memory, reviewed facts and operation cards."""

from __future__ import annotations
import asyncio
import json
import re
from .chat_types import CancelCheck, ChatResult, EmitEvent, StatusSink
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.models.profile import UserProfile
from hello_agents.trading.intent import IntentResult
from hello_agents.api.i18n import t
from hello_agents.api.memory_service import MemoryService
from typing import Any, Dict, List, Optional
import hello_agents.api.chat_semantics as chat_semantics_module
import hello_agents.api.follow_up_suggestions as follow_up_suggestions_module
import hello_agents.api.price_alerts as price_alerts_module
import hello_agents.api.services.concepts as concepts_service
import hello_agents.trading as trading_module
import hello_agents.trading.intent as trading_intent_module
import hello_agents.trading.response_policy as trading_response_policy_module


async def handle_memory_command(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck = None,
    emit: EmitEvent,
    memory_service: MemoryService,
    message: str,
    session_id: str,
    status: StatusSink,
    user_id: str,
    user_meta: str | None,
) -> ChatResult | None:
    if cancel_check and cancel_check():
        raise asyncio.CancelledError()
    memory_command = await asyncio.to_thread(
        memory_service.handle_command,
        user_id,
        message,
        session_id=session_id,
    )
    if memory_command.get("handled"):
        await status(t("status.memory_updating"))
        reply = str(memory_command.get("reply") or t("chat.memory_done_fallback"))
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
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
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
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


def resolve_concept_intent_fallback(message: str, intent: IntentResult) -> IntentResult:
    """Re-route misclassified non-protocol questions out of closed-book concept mode."""

    if intent.intent != trading_intent_module.INTENT_CONCEPT:
        return intent
    if trading_intent_module._is_multi_asset_comparison(message):
        return IntentResult(
            intent=trading_intent_module.INTENT_RISK,
            complexity="complex",
            use_reasoning=True,
            confidence=intent.confidence,
            reason="代币对比与风险分析",
            source=intent.source,
            semantics=intent.semantics,
        )
    if (
        trading_intent_module.is_read_only_request(message)
        and re.search(
            r"双向|往返|round[ -]?trip|执行成本|比较|对比|compare|候选|热门|筛选|discover",
            message or "",
            re.I,
        )
    ):
        return IntentResult(
            intent=trading_intent_module.INTENT_GENERAL,
            complexity="simple",
            use_reasoning=False,
            confidence=intent.confidence,
            reason="通用交易与资产比较咨询（非底层协议闭集）",
            source=intent.source,
            semantics=intent.semantics,
        )
    if concepts_service.has_verified_concept_facts(
        message
    ) or trading_intent_module.is_conceptual_question(message):
        return intent
    return IntentResult(
        intent=trading_intent_module.INTENT_GENERAL,
        complexity="simple",
        use_reasoning=False,
        confidence=intent.confidence,
        reason="通用交易与产品问答（非底层协议闭集）",
        source=intent.source,
        semantics=intent.semantics,
    )


async def handle_reviewed_answer(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck,
    emit: EmitEvent,
    history_rows: list[dict[str, Any]],
    intent: IntentResult,
    message: str,
    profile: UserProfile | None,
    semantics: dict[str, Any],
    session_id: str,
    status: StatusSink,
    user_id: str,
    user_meta: str | None,
) -> ChatResult | None:
    # Flash-classified protocol/mechanism questions use a reviewed closed-book
    # answer. They do not need wallet sync, long-term memory, live tools or
    # a generative model, all of which add latency and can introduce facts
    # that are absent from the reviewed registry.
    safety_reply = trading_response_policy_module.resolve_verified_safety_reply(message)
    if safety_reply is not None and safety_reply.policy == "unconfirmed_transaction":
        # Stored trade events are more specific than a generic uncertainty
        # explanation. Let the normal history/evidence path resolve them;
        # never announce that a known confirmed transaction is unknown.
        if any(
            isinstance(row.get("meta"), dict) and row["meta"].get("trade_status")
            for row in history_rows
        ):
            safety_reply = None
    if (
        safety_reply is not None
        or intent.intent == trading_intent_module.INTENT_CONCEPT
    ):
        await status(
            t("status.intent_product_safety")
            if safety_reply and safety_reply.policy == "product_capability_and_safety"
            else (
                t("status.intent_protocol_safety")
                if safety_reply
                else t("status.intent_protocol_concept")
            )
        )
        if safety_reply is not None:
            reply, fact_references = safety_reply.reply, []
        else:
            reply, fact_references = concepts_service._build_verified_concept_reply(
                message
            )
        await status(
            t("status.safety_non_custodial")
            if safety_reply and safety_reply.policy == "product_capability_and_safety"
            else (
                t("status.safety_assumptions")
                if safety_reply
                else t("status.fact_registry")
            )
        )
        intent_payload = (
            trading_module.IntentResult(
                safety_reply.intent
                if safety_reply
                else trading_intent_module.INTENT_CONCEPT,
                "simple",
                False,
                1.0,
                safety_reply.policy if safety_reply else "确定性协议事实快路径",
                "rules",
            ).to_dict()
            if safety_reply
            else intent.to_dict()
        )
        await emit("intent", intent=intent_payload)
        await emit("answer_delta", delta=reply)
        concept_actions = (
            {"suggestions": [], "source": "deterministic", "reason": "safety_boundary"}
            if safety_reply
            else await follow_up_suggestions_module.plan_contextual_follow_up_actions(
                user_message=message,
                assistant_reply=reply,
                intent_name=trading_intent_module.INTENT_CONCEPT,
                profile=profile,
                history=history_rows[-12:],
                semantic_context=semantics,
            )
        )
        quick_actions = concept_actions["suggestions"]
        context_usage = {
            "budget": None,
            "total_messages": 0,
            "recent_messages": 0,
            "summarized_messages": 0,
            "recalled_memories": 0,
            "recalled_events": 0,
        }
        meta_obj = {
            "quick_actions": quick_actions,
            "deposit_card": None,
            "intent": intent_payload,
            "swap_intent": None,
            "analysis_steps": analysis_steps,
            "actions_source": safety_reply.policy
            if safety_reply
            else concept_actions["source"],
            "actions_model": concept_actions.get("model"),
            "actions_reason": concept_actions.get("reason"),
            "semantic_schema_version": 1,
            "actions_schema_version": 1,
            "stream_mode": "non_stream",
            "memory_update": None,
            "fact_references": fact_references,
            "asset_refs": [],
            "context_usage": context_usage,
        }
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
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
            "intent": intent_payload,
            "swap_intent": None,
            "analysis_steps": analysis_steps,
            "stream_mode": "non_stream",
            "memory_update": None,
            "fact_references": fact_references,
            "context_usage": context_usage,
            "actions_source": meta_obj["actions_source"],
            "actions_model": meta_obj["actions_model"],
            "actions_reason": meta_obj["actions_reason"],
            "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
        }


async def handle_portfolio_card(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck,
    emit: EmitEvent,
    history_rows: list[dict[str, Any]],
    intent: IntentResult,
    message: str,
    profile: UserProfile | None,
    semantics: dict[str, Any],
    session_id: str,
    status: StatusSink,
    user_id: str,
    user_meta: str | None,
) -> ChatResult | None:
    if intent.intent == "balance_query" and semantics.get("show_portfolio") is True:
        # Render a wallet-bound view, never model-generated balances. The
        # client loads the authenticated portfolio endpoint and its timestamp.
        await status(t("status.portfolio_card"))
        reply = t("chat.portfolio_card_reply")
        action_plan = (
            await follow_up_suggestions_module.plan_contextual_follow_up_actions(
                user_message=message,
                assistant_reply=reply,
                history=history_rows,
                profile=profile,
                intent_name=intent.intent,
                semantic_context=semantics,
            )
        )
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        meta_obj = {
            "reply_state": "complete",
            "quick_actions": action_plan["suggestions"],
            "portfolio_card": {"owner_id": user_id, "chain": "solana"},
            "intent": intent.to_dict(),
            "analysis_steps": analysis_steps,
            "semantic_schema_version": 1,
            "actions_schema_version": 1,
            "actions_source": action_plan["source"],
            "actions_model": action_plan.get("model"),
            "actions_reason": action_plan.get("reason"),
            "stream_mode": "non_stream",
        }
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
                ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
            ],
        )
        await emit("answer_delta", delta=reply)
        return {
            "ok": True,
            "reply": reply,
            "user_id": user_id,
            "session_id": session_id,
            **meta_obj,
            "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
        }


async def handle_price_alert(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck = None,
    emit: EmitEvent,
    intent: IntentResult,
    memory_update: dict[str, Any] | None,
    message: str,
    price_alert_clarification: dict[str, Any] | None,
    resolved_price_alert: dict[str, Any] | None,
    session_id: str,
    status: StatusSink,
    user_id: str,
    user_meta: str | None,
) -> ChatResult | None:
    if resolved_price_alert:
        await status(t("status.price_alert_card"))
        symbol = str(resolved_price_alert.get("symbol") or "代币")
        threshold = float(resolved_price_alert.get("threshold_usd") or 0)
        direction_label = (
            "跌破" if resolved_price_alert.get("direction") == "below" else "涨破"
        )
        reply = (
            f"已准备 {symbol} {direction_label} ${threshold:g} 的一次性价格提醒。"
            "请在下方核对代币 mint 与触发条件，再点击「启用提醒」。"
            "提醒只会发送通知，不会自动交易。"
        )
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        await emit("intent", intent=intent.to_dict())
        await emit("answer_delta", delta=reply)
        meta_obj = {
            "quick_actions": [],
            "deposit_card": None,
            "intent": intent.to_dict(),
            "semantic_schema_version": 1,
            "actions_schema_version": 1,
            "swap_intent": None,
            "price_alert_draft": resolved_price_alert,
            "analysis_steps": analysis_steps,
            "actions_source": "deterministic",
            "stream_mode": "non_stream",
            "memory_update": memory_update,
        }
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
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
        await status(t("status.price_alert_options"))
        symbol = str(price_alert_clarification.get("symbol") or "代币")
        mint = str(price_alert_clarification.get("mint") or "")
        direction = price_alert_clarification.get("direction")
        try:
            current_price = (
                await asyncio.to_thread(
                    price_alerts_module.fetch_jupiter_prices_usd, [mint]
                )
            ).get(mint)
        except Exception:
            current_price = None

        quick_actions: List[Dict[str, Any]] = []
        if current_price and current_price > 0:

            def format_threshold(value: float) -> str:
                return f"{value:.10f}".rstrip("0").rstrip(".")

            direction_value = "above" if direction == "above" else "below"
            direction_label = "涨破" if direction_value == "above" else "跌破"
            verb = "上涨" if direction_value == "above" else "回调"
            factors = (
                (1.05, 1.10, 1.20) if direction_value == "above" else (0.95, 0.90, 0.80)
            )
            percentages = (5, 10, 20)
            for percentage, factor in zip(percentages, factors):
                threshold_text = format_threshold(current_price * factor)
                prompt = f"{symbol} {direction_label} ${threshold_text} 提醒我"
                quick_actions.append(
                    {
                        "id": f"alert_{direction_value}_{percentage}",
                        "label": f"✨ {verb} {percentage}% 提醒",
                        "kind": "message",
                        "message": prompt,
                    }
                )
            rows = [
                f"- 「{action['message']}」 → 较当前价{verb}约 {percentage}%"
                for action, percentage in zip(quick_actions, percentages)
            ]
            reply = (
                f"可以设置提醒。你说的“{verb}”没有唯一价格，为避免设错，我先按 {symbol} "
                f"当前参考价 **${format_threshold(current_price)}** 给出三个触发档位。"
                "选择后还会出现提醒确认卡，需要你点击「启用提醒」才会开始监控；不会自动交易。\n\n"
                "**下一步你可以：**\n\n"
                + "\n".join(rows)
                + "\n\n也可以直接输入你自己的价格，例如："
                f"`{symbol} 跌破 0.0024 提醒我`。"
            )
        else:
            reply = (
                f"我可以为 {symbol} 设置价格提醒，但“回调”不是明确的触发条件，"
                "而且当前暂时无法取得实时价格。请告诉我具体触发价，例如："
                f"`{symbol} 跌破 0.0024 提醒我`。提醒只会发送通知，不会自动交易。"
            )

        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        intent_payload = {
            "intent": "price_alert_clarification",
            "source": intent.source,
            "confidence": intent.confidence,
        }
        await emit("intent", intent=intent_payload)
        await emit("answer_delta", delta=reply)
        meta_obj = {
            "quick_actions": quick_actions,
            "deposit_card": None,
            "intent": intent_payload,
            "semantic_schema_version": 1,
            "actions_schema_version": 1,
            "swap_intent": None,
            "price_alert_draft": None,
            "analysis_steps": analysis_steps,
            "actions_source": "deterministic",
            "stream_mode": "non_stream",
            "memory_update": memory_update,
        }
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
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


async def handle_swap_control(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck = None,
    deterministic_swap_control: bool,
    emit: EmitEvent,
    history_rows: list[dict[str, Any]],
    intent: IntentResult,
    memory_context: dict[str, Any],
    memory_update: dict[str, Any] | None,
    message: str,
    profile: UserProfile | None,
    resolved_swap: dict[str, Any] | None,
    semantics: dict[str, Any],
    session_context: dict[str, Any],
    session_id: str,
    status: StatusSink,
    swap_clarification: dict[str, Any] | None,
    swap_follow_up: str | None,
    user_id: str,
    user_meta: str | None,
) -> ChatResult | None:
    # 交易控制必须是确定性的。模型只能解释交易，不能声称已经与浏览器钱包通信。
    # 真正的 order / sign / execute 仍只会在前端 Review 卡片的固定按钮中发生。
    if deterministic_swap_control:
        await status(
            t("status.swap_clarify")
            if swap_clarification
            else t("status.swap_draft")
        )
        swap_payload: Optional[Dict[str, Any]] = None
        if swap_clarification:
            reply, clarification_actions = chat_semantics_module.swap_clarification_ui(
                swap_clarification
            )
        elif resolved_swap:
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
            reply = (
                "已取消当前聊天中尚未提交的兑换草稿。已经提交的交易仍需核查链上结果。"
            )
        elif swap_follow_up == "repeat":
            reply = (
                "没有找到这项资产此前可安全复用的完整交易模板。"
                "请补充支付数量和支付资产；非核心资产还需要从资产发现页选择，"
                "或在指令中附上完整 mint。"
            )
        elif swap_follow_up == "clarify":
            reply = "当前没有正在补充参数的兑换请求。请告诉我要卖出的资产、数量和希望换成的资产。"
        elif swap_follow_up == "modify":
            reply = (
                "当前没有可以修改的未提交兑换草稿。请重新说明支付资产、数量和接收资产。"
            )
        else:
            reply = (
                "当前会话里没有可恢复的待确认交易。请先输入完整交易指令；"
                "非核心资产请从资产发现页选择，或在指令中附上完整 mint。"
            )
        if swap_clarification:
            action_plan = {
                "suggestions": []
                if semantics.get("suppress_follow_ups")
                else clarification_actions,
                "source": "structured_swap_clarification",
            }
        else:
            action_plan = (
                await follow_up_suggestions_module.plan_contextual_follow_up_actions(
                    user_message=message,
                    assistant_reply=reply,
                    profile=profile,
                    swap_intent=swap_payload,
                    intent_name=intent.intent,
                    history=history_rows[-12:],
                    semantic_context=semantics,
                )
            )
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        quick_actions = action_plan["suggestions"]
        await emit("answer_delta", delta=reply)
        trade_draft = (
            {
                "state": "cancelled"
                if swap_follow_up == "cancel"
                else "collecting"
                if swap_clarification
                else "proposed",
                "intent": resolved_swap,
                "source": "flash_semantic_control",
            }
            if resolved_swap or swap_clarification or swap_follow_up == "cancel"
            else None
        )
        meta_obj = {
            "quick_actions": quick_actions,
            "deposit_card": None,
            "intent": intent.to_dict(),
            "semantic_schema_version": 1,
            "actions_schema_version": 1,
            "swap_intent": swap_payload,
            "swap_clarification": swap_clarification,
            "trade_draft": trade_draft,
            "analysis_steps": analysis_steps,
            "actions_source": action_plan["source"],
            "actions_model": action_plan.get("model"),
            "actions_reason": action_plan.get("reason"),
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
        if cancel_check and cancel_check():
            raise asyncio.CancelledError()
        inserted_ids = await asyncio.to_thread(
            _storage.append_messages,
            session_id,
            [
                ("user", message, user_meta),
                ("assistant", reply, json.dumps(meta_obj, ensure_ascii=False)),
            ],
        )
        return {
            "ok": True,
            "reply": reply,
            "user_id": user_id,
            "session_id": session_id,
            "quick_actions": quick_actions,
            "actions_source": meta_obj["actions_source"],
            "actions_model": meta_obj["actions_model"],
            "actions_reason": meta_obj["actions_reason"],
            "deposit_card": None,
            "intent": intent.to_dict(),
            "swap_intent": swap_payload,
            "swap_clarification": swap_clarification,
            "trade_draft": trade_draft,
            "analysis_steps": analysis_steps,
            "stream_mode": "non_stream",
            "memory_update": memory_update,
            "context_usage": meta_obj["context_usage"],
            "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
        }
