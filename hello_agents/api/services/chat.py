"""Orchestrate one turn: intent, context, operation cards, then the agent."""

from __future__ import annotations
import asyncio
import json
import logging
from typing import Any, Dict, List, Optional
import hello_agents.api.chat_assets as chat_assets_module
import hello_agents.api.chat_response as chat_response_module
import hello_agents.api.chat_semantics as chat_semantics_module
import hello_agents.api.context_budget as context_budget_module
import hello_agents.api.services.concepts as concepts_service
import hello_agents.api.services.wallet as wallet_service
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
import hello_agents.trading as trading_module
import hello_agents.trading.intent as trading_intent_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.executors import run_in_external_io
from hello_agents.api.i18n import t
from .chat_types import CancelCheck, ChatExecutor, EventSink

from .chat_shortcuts import (
    handle_memory_command,
    handle_reviewed_answer,
    handle_portfolio_card,
    handle_price_alert,
    handle_swap_control,
    resolve_concept_intent_fallback,
)

from .agent_chat import run_agent_chat

logger = logging.getLogger(__name__)


def build(services: ApplicationServices) -> ChatExecutor:
    _storage = services.storage
    memory_service = services.memory_service
    profile_store = services.profile_store
    solana_trading = services.solana_trading

    async def _execute_chat_turn(
        *,
        user_id: str,
        message: str,
        session_id: str,
        on_event: EventSink = None,
        cancel_check: CancelCheck = None,
        selected_assets: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        selected_assets = chat_assets_module.parse_selected_assets(selected_assets)
        user_meta = (
            json.dumps({"selected_assets": selected_assets}, ensure_ascii=False)
            if selected_assets
            else None
        )
        analysis_steps: List[str] = []

        async def emit(kind: str, **payload: Any) -> None:
            if on_event is not None:
                await on_event({"type": kind, **payload})

        async def status(text: str) -> None:
            analysis_steps.append(text)
            await emit("status", message=text)

        shortcut = await handle_memory_command(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            emit=emit,
            memory_service=memory_service,
            message=message,
            session_id=session_id,
            status=status,
            user_id=user_id,
            user_meta=user_meta,
        )
        if shortcut is not None:
            return shortcut

        history_rows = await asyncio.to_thread(
            _storage.list_messages, session_id, limit=100, latest=True
        )
        history_rows = chat_response_module.repair_protocol_artifact_history(
            history_rows
        )
        profile = await asyncio.to_thread(profile_store.get, user_id)
        wallet_asset_refs = trading_chat_ui_module.asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        await status(t("status.semantic_parse"))
        combined_asset_refs = [
            {**ref, "source": "user_selection"} for ref in selected_assets
        ] + wallet_asset_refs
        if (
            trading_module.classify_trading_intent
            is trading_intent_module.classify_trading_intent
        ):
            intent = await trading_intent_module.aclassify_trading_intent(
                message,
                history=history_rows[-12:],
                asset_refs=combined_asset_refs,
                use_llm=True,
            )
        else:
            intent = await run_in_external_io(
                trading_module.classify_trading_intent,
                message,
                history=history_rows[-12:],
                asset_refs=combined_asset_refs,
                use_llm=True,
            )
        intent = resolve_concept_intent_fallback(message, intent)
        semantics = intent.semantics or {}

        shortcut = await handle_reviewed_answer(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            emit=emit,
            history_rows=history_rows,
            intent=intent,
            message=message,
            profile=profile,
            semantics=semantics,
            session_id=session_id,
            status=status,
            user_id=user_id,
            user_meta=user_meta,
        )
        if shortcut is not None:
            return shortcut

        shortcut = await handle_portfolio_card(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            emit=emit,
            history_rows=history_rows,
            intent=intent,
            message=message,
            profile=profile,
            semantics=semantics,
            session_id=session_id,
            status=status,
            user_id=user_id,
            user_meta=user_meta,
        )
        if shortcut is not None:
            return shortcut

        await status(t("status.session_context"))
        session_context = await asyncio.to_thread(
            context_budget_module.prepare_session_context,
            _storage,
            session_id,
            model_id=(
                trading_module.get_reasoning_model_id()
                if intent.use_reasoning
                else trading_module.get_fast_model_id()
            ),
        )
        history = [
            {"role": row["role"], "content": row["content"]}
            for row in chat_response_module.repair_protocol_artifact_history(
                list(session_context.get("messages") or [])
            )
        ]
        await asyncio.to_thread(
            wallet_service._sync_wallet_snapshot_if_empty, profile_store, user_id
        )
        profile = await asyncio.to_thread(profile_store.get, user_id)
        memory_context = await asyncio.to_thread(
            memory_service.build_context,
            user_id,
            message,
            token_budget=int(
                (session_context.get("budget") or {}).get("long_term_memory") or 4_096
            ),
        )
        memory_update = await asyncio.to_thread(
            memory_service.propose_from_message, message
        )
        system_prompt_parts: List[str] = []
        if profile:
            profile_prompt = concepts_service._trading_system_prompt_extras(profile)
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
        messages: List[Dict[str, Any]] = list(history) + [
            {
                "role": "user",
                "content": chat_assets_module.message_with_asset_context(
                    message, selected_assets
                ),
            }
        ]

        wallet_asset_refs = trading_chat_ui_module.asset_refs_from_wallet_snapshot(
            getattr(profile, "wallet_tokens_snapshot", None) or {}
        )
        # Cached quantities may inform conversation, but cannot fix ALL/percentages.
        # Resolve identities first, then obtain live balances before fixing the
        # quote amount. Failed refreshes leave the request in clarification.
        identity_refs = [
            {key: value for key, value in ref.items() if key != "amount"}
            for ref in wallet_asset_refs
        ]
        controls = chat_semantics_module.resolve_semantic_controls(
            semantics,
            user_message=message,
            history=history_rows,
            wallet_assets=identity_refs,
            selected_assets=selected_assets,
        )
        partial = controls["swap_clarification"] or {}
        metadata_mints = list(
            dict.fromkeys(
                partial[f"{side}_mint"]
                for side in ("input", "output")
                if f"{side}_asset" in partial.get("missing", [])
                and partial.get(f"{side}_mint")
                and not partial.get(f"{side}_symbol")
            )
        )
        metadata_refs: List[Dict[str, str]] = []
        if metadata_mints:
            await status(t("status.asset_info_mint"))
            metadata_refs = [
                ref
                for ref in await asyncio.gather(
                    *(
                        wallet_service._chat_mint_metadata(solana_trading, mint)
                        for mint in metadata_mints
                    )
                )
                if ref
            ]
        needs_balance = (
            partial.get("amount") == "__ALL__"
            or partial.get("amount_percent") is not None
        )
        fresh_assets: Optional[List[Dict[str, str]]] = None
        if needs_balance:
            await status(t("status.wallet_balance_verify"))
            try:
                fresh_assets = await asyncio.wait_for(
                    run_in_external_io(
                        wallet_service._fresh_chat_wallet_assets, profile
                    ),
                    timeout=10,
                )
            except TimeoutError:
                fresh_assets = None
            wallet_asset_refs = fresh_assets or []
        else:
            wallet_asset_refs = identity_refs
        if metadata_mints or needs_balance:
            controls = chat_semantics_module.resolve_semantic_controls(
                semantics,
                user_message=message,
                history=history_rows,
                wallet_assets=wallet_asset_refs,
                selected_assets=selected_assets,
                trusted_assets=identity_refs + metadata_refs,
                balance_verified=bool(needs_balance and fresh_assets is not None),
            )
        swap_follow_up = controls["swap_control"]
        resolved_swap = controls["swap_intent"]
        swap_clarification = controls["swap_clarification"]
        resolved_price_alert = controls["price_alert"]
        price_alert_clarification = controls["price_alert_clarification"]
        shortcut = await handle_price_alert(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            emit=emit,
            intent=intent,
            memory_update=memory_update,
            message=message,
            price_alert_clarification=price_alert_clarification,
            resolved_price_alert=resolved_price_alert,
            session_id=session_id,
            status=status,
            user_id=user_id,
            user_meta=user_meta,
        )
        if shortcut is not None:
            return shortcut

        deterministic_swap_control = bool(
            resolved_swap
            or swap_clarification
            or swap_follow_up
            in {"clarify", "modify", "quote", "confirm", "cancel", "repeat"}
        )
        await emit("intent", intent=intent.to_dict())

        shortcut = await handle_swap_control(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            deterministic_swap_control=deterministic_swap_control,
            emit=emit,
            history_rows=history_rows,
            intent=intent,
            memory_context=memory_context,
            memory_update=memory_update,
            message=message,
            profile=profile,
            resolved_swap=resolved_swap,
            semantics=semantics,
            session_context=session_context,
            session_id=session_id,
            status=status,
            swap_clarification=swap_clarification,
            swap_follow_up=swap_follow_up,
            user_id=user_id,
            user_meta=user_meta,
        )
        if shortcut is not None:
            return shortcut

        return await run_agent_chat(
            _storage=_storage,
            analysis_steps=analysis_steps,
            cancel_check=cancel_check,
            emit=emit,
            history=history,
            intent=intent,
            memory_context=memory_context,
            memory_update=memory_update,
            message=message,
            messages=messages,
            on_event=on_event,
            profile=profile,
            resolved_swap=resolved_swap,
            semantics=semantics,
            session_context=session_context,
            session_id=session_id,
            status=status,
            system_prompt_extra=system_prompt_extra,
            user_id=user_id,
            user_meta=user_meta,
            on_llm_success=services.record_llm_runtime_success,
            on_llm_error=services.record_llm_runtime_failure,
        )

    return _execute_chat_turn
