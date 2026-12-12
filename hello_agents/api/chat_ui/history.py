"""Chat UI history policy."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .action_parser import (
    _is_actionable_chip,
)
from .assets import (
    _meta_swap_intent,
    _wallet_action_assets,
)
from .intents import (
    classify_swap_follow_up,
    resolve_chat_swap_intent,
)
from .patterns import (
    _MINT,
)
from .reply_contract import (
    strip_inline_action_section,
    user_context_allows_deposit_guidance,
)
from .suggestions import (
    build_safe_follow_up_actions,
)


def hydrate_legacy_swap_intents(
    history_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """为修复前的历史会话恢复最后一张可核对的交易卡片。

    旧版本会把金额和完整 mint 只写进正文，``meta.swap_intent`` 为空，导致刷新后
    前端无法渲染 Review 卡。这里仅在同一会话里按顺序重放明确的买入/兑换指令与
    报价、确认控制，并且只把最后一个仍未取消/成功的精确 mint 意图暴露给前端。
    恢复只影响 API 返回值，不会篡改历史正文、请求报价或创建 Jupiter order。
    """
    # A Flash-parsed conversation already has authoritative control metadata.
    # Replaying its prose through the old regex parser could revive a declined
    # or hypothetical trade on reload. Legacy recovery is only for old sessions.
    if any(
        isinstance(row.get("meta"), dict)
        and row["meta"].get("semantic_schema_version") == 1
        for row in history_rows or []
        if isinstance(row, dict)
    ):
        return list(history_rows or [])
    public_rows: List[Dict[str, Any]] = []
    resolver_rows: List[Dict[str, Any]] = []
    pending_for_reply: Optional[Dict[str, Any]] = None
    last_recovered: Optional[Tuple[int, Dict[str, Any]]] = None

    for raw_row in list(history_rows or []):
        row = dict(raw_row or {})
        raw_meta = row.get("meta")
        row["meta"] = dict(raw_meta) if isinstance(raw_meta, dict) else raw_meta
        working_row = dict(row)
        if isinstance(row.get("meta"), dict):
            working_row["meta"] = dict(row["meta"])

        role = str(row.get("role") or "")
        content = str(row.get("content") or "")
        if role == "user":
            follow_up = classify_swap_follow_up(content)
            if follow_up == "cancel":
                pending_for_reply = None
                last_recovered = None
            else:
                pending_for_reply = resolve_chat_swap_intent(
                    content,
                    resolver_rows,
                    asset_refs=asset_refs,
                )
        elif role == "assistant":
            meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
            trade_status = meta.get("trade_status") if isinstance(meta, dict) else None
            if (
                isinstance(trade_status, dict)
                and trade_status.get("status") == "success"
            ):
                last_recovered = None

            existing = _meta_swap_intent(row)
            if pending_for_reply and not existing:
                recovered = dict(pending_for_reply)
                recovered["auto_preview"] = False
                working_meta = (
                    dict(working_row.get("meta"))
                    if isinstance(working_row.get("meta"), dict)
                    else {}
                )
                working_meta["swap_intent"] = recovered
                working_row["meta"] = working_meta
                last_recovered = (len(public_rows), recovered)
            pending_for_reply = None

        public_rows.append(row)
        resolver_rows.append(working_row)

    if last_recovered:
        index, recovered = last_recovered
        target = dict(public_rows[index])
        target_meta = (
            dict(target.get("meta")) if isinstance(target.get("meta"), dict) else {}
        )
        target_meta["swap_intent"] = recovered
        target_meta["trade_draft"] = {
            "state": "proposed",
            "intent": recovered,
            "source": "legacy_history_recovery",
        }
        target["meta"] = target_meta
        public_rows[index] = target

    return public_rows


def _actions_need_wallet_grounding(actions: Any, profile: Any) -> bool:
    if not _wallet_action_assets(profile) or not isinstance(actions, list):
        return False
    wallet_action_ids = {
        "balance",
        "refresh_balance",
        "check_balance",
        "check_bal",
        "analyze",
        "analyze_holdings",
        "core_assets",
    }
    for action in actions:
        if (
            not isinstance(action, dict)
            or str(action.get("id") or "") not in wallet_action_ids
        ):
            continue
        blob = " ".join(
            str(action.get(key) or "") for key in ("label", "message", "description")
        )
        if not re.search(_MINT, blob) or not re.search(r"\d+(?:\.\d+)?", blob):
            return True
    return False


def repair_ungrounded_history_actions(
    history_rows: Optional[List[Dict[str, Any]]],
    *,
    profile: Any = None,
) -> List[Dict[str, Any]]:
    """Repair legacy candidate actions that have no matching discovery evidence.

    Older messages derived actions from answer keywords, so even a greeting could persist
    ``compare_candidates``. The repair only affects the API response copy and never
    rewrites stored conversation data.
    """
    repaired: List[Dict[str, Any]] = []
    latest_user_message = ""
    for raw_row in list(history_rows or []):
        row = dict(raw_row or {})
        if (
            isinstance(row.get("meta"), dict)
            and row["meta"].get("actions_schema_version") == 1
        ):
            # Structured Flash actions were validated before persistence. Do
            # not reinterpret their wording or replace them with legacy menus.
            repaired.append(row)
            continue
        if str(row.get("role") or "") == "user":
            latest_user_message = str(row.get("content") or "")
            repaired.append(row)
            continue
        if str(row.get("role") or "") == "assistant":
            row["content"] = strip_inline_action_section(str(row.get("content") or ""))
        raw_meta = row.get("meta")
        if not isinstance(raw_meta, dict):
            repaired.append(row)
            continue
        meta = dict(raw_meta)
        actions = meta.get("quick_actions")
        has_invalid_action = any(
            not _is_actionable_chip(action)
            for action in (actions if isinstance(actions, list) else [])
        )
        has_candidate_dependency = any(
            isinstance(action, dict)
            and (
                str(action.get("id") or "") == "compare_candidates"
                or "本轮候选资产" in str(action.get("message") or "")
            )
            for action in (actions if isinstance(actions, list) else [])
        )
        intent_data = meta.get("intent") if isinstance(meta.get("intent"), dict) else {}
        intent_name = str(intent_data.get("intent") or "")
        refs = (
            meta.get("asset_refs") if isinstance(meta.get("asset_refs"), list) else []
        )
        discovery_symbols = {
            str(ref.get("symbol") or "").strip().upper()
            for ref in refs
            if isinstance(ref, dict)
            and str(ref.get("source") or "") == "discover_solana_assets"
            and str(ref.get("symbol") or "").strip()
        }
        candidate_is_ungrounded = has_candidate_dependency and (
            intent_name != "asset_discovery" or len(discovery_symbols) < 2
        )
        missing_fee_reserve_actions = bool(
            not actions
            and meta.get("actions_source") != "bailian_flash"
            and intent_name == "concept_explanation"
            and user_context_allows_deposit_guidance(latest_user_message)
        )
        if (
            has_invalid_action
            or candidate_is_ungrounded
            or missing_fee_reserve_actions
            or _actions_need_wallet_grounding(actions, profile)
        ):
            meta["quick_actions"] = build_safe_follow_up_actions(
                user_message=latest_user_message,
                assistant_reply=str(row.get("content") or ""),
                profile=profile,
                swap_intent=_meta_swap_intent({"meta": meta}),
                intent_name=intent_name,
                asset_refs=refs,
            )
            meta["actions_source"] = "deterministic_repair"
            row["meta"] = meta
        repaired.append(row)
    return repaired
