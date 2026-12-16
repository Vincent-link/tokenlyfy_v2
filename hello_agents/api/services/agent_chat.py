"""Agent execution, evidence policy, actions and persistence."""

from __future__ import annotations
import asyncio
from .chat_types import CancelCheck, ChatResult, EmitEvent, StatusSink
from .chat_types import EventSink
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.models.profile import UserProfile
from hello_agents.trading.intent import IntentResult
import json
import time
from typing import Any, Dict, List, Optional
import hello_agents.api.chat_response as chat_response_module
import hello_agents.api.chat_semantics as chat_semantics_module
import hello_agents.api.configuration as configuration_module
import hello_agents.api.engine_events as engine_events_module
import hello_agents.api.follow_up_suggestions as follow_up_suggestions_module
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
from hello_agents.observability.metrics import METRICS
import hello_agents.trading as trading_module
import hello_agents.trading.output_policy_pipeline as output_policy_pipeline_module

_TOOL_PROGRESS_LABELS = {
    "get_balance": "钱包余额工具 · 查询最新余额",
    "discover_solana_assets": "资产发现工具 · 获取 Solana 候选资产",
    "inspect_solana_token_risk": "技术检查工具 · 核验代币权限与流动性",
    "compare_solana_tokens": "资产对比工具 · 比较候选资产",
    "preview_tx": "交易预览工具 · 计算报价与费用",
}


async def run_agent_chat(
    *,
    _storage: TradingStorage,
    analysis_steps: list[str],
    cancel_check: CancelCheck,
    emit: EmitEvent,
    history: list[dict[str, Any]],
    intent: IntentResult,
    memory_context: dict[str, Any],
    memory_update: dict[str, Any] | None,
    message: str,
    messages: list[dict[str, Any]],
    on_event: EventSink,
    profile: UserProfile | None,
    resolved_swap: dict[str, Any] | None,
    semantics: dict[str, Any],
    session_context: dict[str, Any],
    session_id: str,
    status: StatusSink,
    system_prompt_extra: str,
    user_id: str,
    user_meta: str | None,
) -> ChatResult:
    turn_started_at = time.monotonic()
    first_delta_at: Optional[float] = None
    await status("意图识别 · 已确定所需链上数据")
    preview_ui = chat_semantics_module.structured_chat_ui(
        profile, semantics, swap_intent=resolved_swap
    )
    has_swap_card = bool(preview_ui.get("swap_intent"))
    allow_deposit_guidance = semantics.get("allow_deposit_guidance") is True
    allow_trade_guidance = intent.intent in {"quote", "swap"}
    live_filter = output_policy_pipeline_module.LiveLineContractFilter(
        has_swap_card=has_swap_card,
        allow_deposit_guidance=allow_deposit_guidance,
        allow_trade_guidance=allow_trade_guidance,
    )
    native_stream_parts: List[str] = []
    tool_asset_refs: List[Dict[str, Any]] = []
    engine_trace = engine_events_module.PublicEngineTrace()
    engine_sink_open = True
    event_loop = asyncio.get_running_loop()

    async def record_engine_event(event: Dict[str, Any]) -> None:
        if not engine_sink_open or (cancel_check and cancel_check()):
            return
        clean = engine_trace.record(event)
        if clean is not None:
            await emit("engine_event", event=clean)

    def on_engine_event(event: Dict[str, Any]) -> None:
        if not engine_sink_open or (cancel_check and cancel_check()):
            return
        future = asyncio.run_coroutine_threadsafe(
            record_engine_event(event), event_loop
        )
        try:
            future.result(timeout=2)
        except Exception:
            # Observability is best effort; a disconnected browser must not
            # keep this observer queued or expose exception details.
            future.cancel()

    stream_mode = "non_stream"
    assistant: Any = None
    try:
        assistant = trading_module.create_trading_assistant(
            use_reasoning=intent.use_reasoning,
            intent=intent,
            bound_connections=getattr(profile, "wallet_connections", None) or [],
            required_tools={"get_balance"}
            if intent.intent == "balance_query"
            else None,
        )
        model_system_prompt_extra = "\n\n".join(
            part
            for part in (
                system_prompt_extra,
                trading_chat_ui_module.NO_SWAP_CARD_SYSTEM_PROMPT,
            )
            if part
        )
        if model_system_prompt_extra:
            # Public engine boundary; retain compatibility with older
            # explicitly injected assistants used by integrators/tests.
            context_target = (
                assistant
                if hasattr(type(assistant), "system_prompt")
                else assistant._agent
            )
            context_target.system_prompt = (
                (context_target.system_prompt or "")
                + "\n\n"
                + model_system_prompt_extra
            )
        engine_kwargs: Dict[str, Any] = {}
        if getattr(assistant, "supports_engine_events", False) is True:
            engine_kwargs["on_event"] = on_engine_event
        if getattr(assistant, "supports_short_circuit", False) is True:
            def _short_circuit_check(tool_rows: List[Dict[str, str]]) -> Optional[str]:
                match = output_policy_pipeline_module.resolve_deterministic_tool_reply(
                    message, tool_rows
                )
                return match.reply if match is not None else None

            engine_kwargs["short_circuit_check"] = _short_circuit_check
        if on_event is not None and callable(getattr(assistant, "run_stream", None)):
            stream_mode = "provider_native"
            loop = asyncio.get_running_loop()
            stream_started = False
            reported_tools: set[str] = set()

            def run_on_loop(coro: Any) -> None:
                if cancel_check and cancel_check():
                    coro.close()
                    return
                future = asyncio.run_coroutine_threadsafe(coro, loop)
                try:
                    future.result(timeout=10)
                except Exception:
                    future.cancel()

            def on_token(delta: str) -> None:
                nonlocal stream_started, first_delta_at
                if not delta or (cancel_check and cancel_check()):
                    return
                if not stream_started:
                    stream_started = True
                    run_on_loop(status("回答生成 · 正在组织查询结果"))
                native_stream_parts.append(delta)
                live_chunk = live_filter.push(delta)
                if live_chunk:
                    if first_delta_at is None:
                        first_delta_at = time.monotonic()
                    run_on_loop(emit("answer_delta", delta=live_chunk))

            def on_tool_call(name: str) -> None:
                live_filter.disable()
                if (
                    not name
                    or name in reported_tools
                    or (cancel_check and cancel_check())
                ):
                    return
                reported_tools.add(name)
                label = _TOOL_PROGRESS_LABELS.get(name, "链上数据工具 · 读取所需数据")
                run_on_loop(status(label))

            def on_tool_result(name: str, result: str) -> None:
                live_filter.disable()
                if not result or (cancel_check and cancel_check()):
                    return
                tool_asset_refs.extend(
                    trading_chat_ui_module.trusted_asset_refs_from_tool_result(
                        name, result
                    )
                )
                normalized = result.lstrip()
                if not normalized.startswith("错误："):
                    return
                prefix = _TOOL_PROGRESS_LABELS.get(name, "链上数据工具").split(
                    " · ", 1
                )[0]
                if "响应超时" in normalized:
                    text = f"{prefix} · 实时查询超时，改用已同步数据继续"
                else:
                    text = f"{prefix} · 暂时不可用，继续生成可验证说明"
                run_on_loop(status(text))

            reply_raw = await asyncio.to_thread(
                assistant.run_stream,
                messages,
                on_token=on_token,
                on_tool_call=on_tool_call,
                on_tool_result=on_tool_result,
                cancel_check=cancel_check,
                **engine_kwargs,
            )
        else:
            reply_raw = await asyncio.to_thread(
                assistant.run,
                messages,
                cancel_check=cancel_check,
                **engine_kwargs,
            )
    except Exception as exc:
        raise RuntimeError(configuration_module._friendly_llm_error(exc)) from exc
    finally:
        engine_sink_open = False
        llm_client = getattr(assistant, "llm", None) if assistant is not None else None
        if llm_client is not None:
            aclose_fn = getattr(llm_client, "aclose", None)
            close_fn = getattr(llm_client, "close", None)
            try:
                if callable(aclose_fn):
                    await aclose_fn()
                elif callable(close_fn):
                    close_fn()
            except Exception:
                pass

    if cancel_check and cancel_check():
        # Cancellation never proceeds to action generation or persistence.
        raise asyncio.CancelledError()
    analysis_steps[:] = engine_trace.merge_steps(analysis_steps)
    protocol_error = (
        "TOOL_EVIDENCE_UNAVAILABLE"
        if getattr(assistant, "last_protocol_error", None)
        else None
    )

    # 非流式路径没有 on_tool_result 回调；从本轮 Agent 轨迹补齐。只通过
    # 白名单解析器提取 symbol/mint，原始工具输出不会进入会话元数据。
    raw_tool_results = getattr(assistant, "last_tool_results", None)
    if raw_tool_results is None:
        raw_tool_results = getattr(
            getattr(assistant, "_agent", None), "last_tool_results", []
        )
    for tool_result in raw_tool_results if isinstance(raw_tool_results, list) else []:
        if not isinstance(tool_result, dict):
            continue
        tool_asset_refs.extend(
            trading_chat_ui_module.trusted_asset_refs_from_tool_result(
                str(tool_result.get("name") or ""),
                tool_result.get("result"),
            )
        )
    tool_asset_refs = list(
        {
            (str(ref.get("symbol") or ""), str(ref.get("mint") or "")): ref
            for ref in tool_asset_refs
            if isinstance(ref, dict)
        }.values()
    )

    # The answer is display text. Actions have a separate structured Flash
    # response; do not parse Markdown tables/lists into executable controls.
    reply_preview = str(reply_raw or "").strip()
    short_circuited = getattr(assistant, "last_short_circuited", False) is True
    if on_event is not None and not native_stream_parts and reply_preview and not short_circuited:
        # 只用于不支持流接口的自定义 Agent 兼容路径；正式 TradingAgent 不走这里。
        stream_mode = "compatibility_fallback"
        await status("回答生成 · 正在组织查询结果")

    await status("结果校验 · 核对数据前提与可执行的下一步")
    structured_recommendation = (
        trading_chat_ui_module.structured_recommendation_from_refs(tool_asset_refs)
    )
    policy_result = output_policy_pipeline_module.apply_output_policies(
        reply_raw=reply_preview,
        message=message,
        tool_results=raw_tool_results if isinstance(raw_tool_results, list) else [],
        structured_recommendation=structured_recommendation,
        has_swap_card=has_swap_card,
        allow_deposit_guidance=allow_deposit_guidance,
        allow_trade_guidance=allow_trade_guidance,
    )
    reply = policy_result.reply
    if protocol_error:
        # The engine already supplied a bounded recovery explanation. Do
        # not convert a protocol failure into advice or a new trade card.
        reply = str(reply_raw or "")
    if not isinstance(reply, str) or not reply.strip():
        # Also protect custom engines and action-section-only output. Never
        # persist or emit an empty assistant message as a successful turn.
        raise RuntimeError("Empty displayable assistant answer")

    if short_circuited:
        stream_mode = "deterministic_shortcut"
    elif on_event is None:
        stream_mode = "non_stream"
    elif not native_stream_parts:
        stream_mode = "compatibility_fallback"
    else:
        stream_mode = "provider_native"

    already_emitted = live_filter.emitted_text
    if short_circuited:
        delivery_mode = "deterministic_shortcut"
    elif on_event is None:
        delivery_mode = "non_stream"
    elif live_filter.has_emitted:
        delivery_mode = (
            "live_stream"
            if reply.startswith(already_emitted)
            else "live_stream_reconciled"
        )
    else:
        delivery_mode = "buffered_verified"

    if on_event is not None and reply:
        # 已实时校验发出的前缀不再重复发送；剩余未发尾部按块补齐，确保
        # 浏览器拼接的全部 answer_delta 与 done.response.reply 严格一致。
        if already_emitted and reply.startswith(already_emitted):
            remaining = reply[len(already_emitted) :]
            for start in range(0, len(remaining), 320):
                await emit("answer_delta", delta=remaining[start : start + 320])
        elif not already_emitted:
            if first_delta_at is None:
                first_delta_at = time.monotonic()
            for start in range(0, len(reply), 320):
                await emit("answer_delta", delta=reply[start : start + 320])

    METRICS.observe_chat_ttft(
        delivery_mode,
        (first_delta_at if first_delta_at is not None else time.monotonic()) - turn_started_at,
    )
    action_history = chat_response_module.repair_protocol_artifact_history(
        list(session_context.get("action_history") or history)
    )
    action_plan: Dict[str, Any]
    if protocol_error:
        action_plan = {
            "suggestions": [],
            "source": "deterministic_fallback",
            "model": None,
            "reason": "tool_protocol_unavailable",
        }
    else:
        await status("后续建议 · 根据本轮结果选择下一步")
        action_plan = (
            await follow_up_suggestions_module.plan_contextual_follow_up_actions(
                max_wait_seconds=0.5,
                user_message=message,
                assistant_reply=reply,
                profile=profile,
                swap_intent=preview_ui.get("swap_intent"),
                intent_name=intent.intent,
                asset_refs=tool_asset_refs,
                history=action_history,
                semantic_context=semantics,
            )
        )
    quick_actions = action_plan["suggestions"]
    actions_source = action_plan["source"]
    ui = (
        {"quick_actions": [], "deposit_card": None, "swap_intent": None}
        if protocol_error
        else chat_semantics_module.structured_chat_ui(
            profile,
            semantics,
            swap_intent=resolved_swap,
            quick_actions=quick_actions,
        )
    )
    meta_obj = {
        "reply_state": "recoverable_error" if protocol_error else "complete",
        "error_code": protocol_error,
        "retryable": bool(protocol_error),
        "quick_actions": ui.get("quick_actions") or quick_actions or [],
        "portfolio_card": {"owner_id": user_id, "chain": "solana"}
        if semantics.get("show_portfolio") is True and not protocol_error
        else None,
        "deposit_card": ui.get("deposit_card"),
        "intent": intent.to_dict(),
        "semantic_schema_version": 1,
        "actions_schema_version": 1,
        "swap_intent": ui.get("swap_intent"),
        "asset_refs": tool_asset_refs,
        "follow_up_asset_refs": follow_up_suggestions_module.collect_follow_up_asset_refs(
            tool_asset_refs, action_history
        ),
        "analysis_steps": analysis_steps,
        "execution_events": engine_trace.events,
        "actions_source": actions_source,
        "actions_model": action_plan.get("model"),
        "actions_reason": action_plan.get("reason"),
        "stream_mode": stream_mode,
        "delivery_mode": delivery_mode,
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
    assistant_meta = json.dumps(meta_obj, ensure_ascii=False)
    inserted_ids = await asyncio.to_thread(
        _storage.append_messages,
        session_id,
        [("user", message, user_meta), ("assistant", reply, assistant_meta)],
    )
    return {
        "ok": True,
        "reply_state": meta_obj["reply_state"],
        "error_code": meta_obj["error_code"],
        "retryable": meta_obj["retryable"],
        "reply": reply,
        "user_id": user_id,
        "session_id": session_id,
        "quick_actions": meta_obj["quick_actions"],
        "portfolio_card": meta_obj["portfolio_card"],
        "actions_source": actions_source,
        "actions_model": action_plan.get("model"),
        "actions_reason": action_plan.get("reason"),
        "deposit_card": meta_obj["deposit_card"],
        "intent": intent.to_dict(),
        "swap_intent": meta_obj["swap_intent"],
        "analysis_steps": analysis_steps,
        "execution_events": engine_trace.events,
        "stream_mode": stream_mode,
        "delivery_mode": delivery_mode,
        "memory_update": meta_obj["memory_update"],
        "context_usage": meta_obj["context_usage"],
        "assistant_message_id": inserted_ids[-1] if inserted_ids else None,
    }
