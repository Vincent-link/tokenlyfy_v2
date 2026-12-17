"""Chat UI intents policy."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
from hello_agents.trading.intent import (
    current_action_request_text,
    is_read_only_request,
    is_swap_request_declined,
)
from hello_agents.trading.schemas import (
    MINT_BY_SYMBOL,
    build_swap_intent,
    normalize_swap_intent,
)

from .assets import (
    _latest_symbol_mint,
    _meta_swap_intent,
)
from .patterns import (
    _ALL_TO_TOKEN_DRAFT,
    _CANCEL_FOLLOW_UP,
    _CANCEL_FOLLOW_UP_EN,
    _CONFIRM_FOLLOW_UP,
    _CONFIRM_FOLLOW_UP_EN,
    _CORE_TO_MINT_SWAP,
    _CORE_TO_TOKEN_DRAFT,
    _DEPOSIT_TRIG,
    _MINT_TO_CORE_SWAP,
    _MINT_TO_MINT_SWAP,
    _NON_EXECUTION_MARKERS,
    _PARENTHESIZED_MINT,
    _PRICE_ALERT_DRAFT,
    _PRICE_ALERT_DRAFT_EN,
    _PRICE_ALERT_EDUCATION,
    _PRICE_ALERT_NEGATION,
    _PRICE_ALERT_PULLBACK,
    _PRICE_ALERT_RALLY,
    _PRICE_ALERT_REQUEST,
    _QUOTE_FOLLOW_UP,
    _QUOTE_FOLLOW_UP_EN,
    _REPEAT_BUY_FOLLOW_UP,
    _REPEAT_BUY_FOLLOW_UP_EN,
    _SWAP_GENERIC,
    _TOKEN_SYMBOL,
)


def _current_swap_request(user_message: str) -> str:
    text = current_action_request_text(user_message)
    if is_read_only_request(user_message) or is_swap_request_declined(user_message):
        return ""
    return text


def _current_price_alert_request(user_message: str) -> str:
    text = current_action_request_text(user_message)
    if (
        is_read_only_request(user_message)
        or _PRICE_ALERT_NEGATION.search(text)
        or _PRICE_ALERT_EDUCATION.search(text)
    ):
        return ""
    return text


def _chain_label(chain_id: str) -> str:
    c = (chain_id or "").lower()
    if "solana" in c or c == "solana":
        return "Solana（SOL / SPL）"
    return "Solana（SOL / SPL）"


def _network_short(chain_id: str) -> str:
    lab = _chain_label(chain_id)
    return lab.split("（")[0] if "（" in lab else lab


def pick_deposit_address(connections: List[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """从已绑定连接中选收款地址：优先 Solana。"""
    if not connections:
        return None
    for row in connections:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("chain_id", "")).strip()
        addr = str(row.get("address", "")).strip()
        if addr and ("solana" in cid.lower() or cid == "solana"):
            return {
                "address": addr,
                "chain_label": "Solana（SOL / SPL）",
                "network": "Solana",
            }
    row = connections[0]
    if not isinstance(row, dict):
        return None
    addr = str(row.get("address", "")).strip()
    cid = str(row.get("chain_id", "")).strip()
    if not addr:
        return None
    cl = _chain_label(cid)
    return {
        "address": addr,
        "chain_label": cl,
        "network": _network_short(cid),
    }


def user_wants_deposit_card(user_message: str) -> bool:
    t = user_message.strip()
    if t in ("展示充值二维码", "✨ 展示充值二维码"):
        return True
    return bool(_DEPOSIT_TRIG.search(user_message))


def parse_sol_usdc_swap_intent(user_message: str) -> Optional[Dict[str, Any]]:
    """兼容旧名：解析 SOL→USDC ExactIn。"""
    intent = parse_solana_swap_intent(user_message)
    if not intent:
        return None
    if intent.get("input_symbol") == "SOL" and intent.get("output_symbol") == "USDC":
        return intent
    return None


def parse_usdc_sol_swap_intent(user_message: str) -> Optional[Dict[str, Any]]:
    """兼容旧名：解析 USDC→SOL ExactIn。"""
    intent = parse_solana_swap_intent(user_message)
    if not intent:
        return None
    if intent.get("input_symbol") == "USDC" and intent.get("output_symbol") == "SOL":
        return intent
    return None


def parse_solana_swap_intent(user_message: str) -> Optional[Dict[str, Any]]:
    """解析核心符号或带完整 mint 的任意 Solana ExactIn 交易对。"""
    text = _current_swap_request(user_message)
    if not text:
        return None
    custom = _MINT_TO_MINT_SWAP.search(text)
    if custom:
        return normalize_swap_intent(
            build_swap_intent(
                custom.group("input_symbol"),
                custom.group("output_symbol"),
                custom.group("amount"),
                input_mint=custom.group("input_mint"),
                output_mint=custom.group("output_mint"),
            )
        )
    custom = _CORE_TO_MINT_SWAP.search(text)
    if custom:
        return normalize_swap_intent(
            build_swap_intent(
                custom.group("input_symbol"),
                custom.group("output_symbol"),
                custom.group("amount"),
                output_mint=custom.group("output_mint"),
            )
        )
    custom = _MINT_TO_CORE_SWAP.search(text)
    if custom:
        return normalize_swap_intent(
            build_swap_intent(
                custom.group("input_symbol"),
                custom.group("output_symbol"),
                custom.group("amount"),
                input_mint=custom.group("input_mint"),
            )
        )

    m = _SWAP_GENERIC.search(text)
    if not m:
        return None
    amount = (m.group("a1") or m.group("a2") or m.group("a3") or "").strip()
    inp = (m.group("in1") or m.group("in2") or m.group("in3") or "").strip().upper()
    out = (m.group("out1") or m.group("out2") or m.group("out3") or "").strip().upper()
    return normalize_swap_intent(build_swap_intent(inp, out, amount))


def classify_swap_follow_up(user_message: str) -> Optional[str]:
    """识别只对当前交易草稿有意义的短指令，不让它们落回 LLM 伪执行。"""
    compact = re.sub(r"\s+", "", user_message or "")
    if not compact or len(compact) > 32:
        return None
    spaced = re.sub(r"\s+", " ", (user_message or "").strip())
    if _CANCEL_FOLLOW_UP.fullmatch(compact) or _CANCEL_FOLLOW_UP_EN.fullmatch(spaced):
        return "cancel"
    if _QUOTE_FOLLOW_UP.fullmatch(compact) or _QUOTE_FOLLOW_UP_EN.fullmatch(spaced):
        return "quote"
    if _CONFIRM_FOLLOW_UP.fullmatch(compact) or _CONFIRM_FOLLOW_UP_EN.fullmatch(spaced):
        return "confirm"
    if _REPEAT_BUY_FOLLOW_UP.fullmatch(compact) or _REPEAT_BUY_FOLLOW_UP_EN.fullmatch(spaced):
        return "repeat"
    return None


def _swap_draft_from_message(user_message: str) -> Optional[Dict[str, str]]:
    """解析尚未解析 mint 的 ExactIn 草稿；风险研判类问题不视为执行指令。"""
    text = _current_swap_request(user_message)
    if _NON_EXECUTION_MARKERS.search(text):
        return None
    all_match = _ALL_TO_TOKEN_DRAFT.search(text)
    if all_match:
        return {
            "amount": "__ALL__",
            "input_symbol": (
                all_match.group("input_symbol_1")
                or all_match.group("input_symbol_2")
                or ""
            )
            .strip()
            .upper(),
            "output_symbol": all_match.group("output_symbol").strip().upper(),
        }
    match = _CORE_TO_TOKEN_DRAFT.search(text)
    if not match:
        return None
    return {
        "amount": match.group("amount").strip(),
        "input_symbol": match.group("input_symbol").strip().upper(),
        "output_symbol": match.group("output_symbol").strip().upper(),
    }


def _wallet_amount_for_symbol(
    symbol: str,
    mint: str,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[str]:
    """Resolve an `all holdings` amount only from the authenticated wallet snapshot."""
    sym = (symbol or "").strip().upper()
    candidates: List[Decimal] = []
    for ref in list(asset_refs or []):
        if not isinstance(ref, dict):
            continue
        if str(ref.get("symbol") or "").strip().upper() != sym:
            continue
        ref_mint = str(ref.get("mint") or "").strip()
        if mint and ref_mint and ref_mint != mint:
            continue
        raw = str(ref.get("amount") or "").replace(",", "").strip()
        try:
            value = Decimal(raw)
        except (InvalidOperation, ValueError):
            continue
        if value > 0:
            candidates.append(value)
    if len(candidates) != 1:
        return None
    amount = candidates[0]
    # “全部 SOL”不能在缺少待签交易的情况下被静默改写成一个猜测金额。
    # 网络费、优先费及可能的账户创建费都依赖实际交易；固定扣除 0.01 SOL
    # 既可能过多也可能不足。要求用户给出明确数量，或在交易卡拿到结构化
    # 费用预检后采用后端返回的 suggested_amount。
    if sym == "SOL":
        return None
    rendered = format(amount, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _resolve_swap_draft(
    user_message: str,
    rows: List[Dict[str, Any]],
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    draft = _swap_draft_from_message(user_message)
    if not draft:
        return None
    context_rows = [*rows, {"role": "user", "content": user_message, "meta": None}]
    input_mint = _latest_symbol_mint(draft["input_symbol"], context_rows, asset_refs)
    output_mint = _latest_symbol_mint(draft["output_symbol"], context_rows, asset_refs)

    # 兼容界面和旧回答曾提示用户使用的 `TOKEN（完整 Mint）` 格式。仅当本轮
    # 恰有一个非核心资产尚未解析、且括号内恰有一个地址时才绑定，避免猜测。
    unresolved_sides: List[str] = []
    if draft["input_symbol"] not in MINT_BY_SYMBOL and not input_mint:
        unresolved_sides.append("input")
    if draft["output_symbol"] not in MINT_BY_SYMBOL and not output_mint:
        unresolved_sides.append("output")
    explicit_mints = list(
        dict.fromkeys(_PARENTHESIZED_MINT.findall(user_message or ""))
    )
    if len(unresolved_sides) == 1 and len(explicit_mints) == 1:
        if unresolved_sides[0] == "input":
            input_mint = explicit_mints[0]
        else:
            output_mint = explicit_mints[0]

    amount = draft["amount"]
    if amount == "__ALL__":
        amount = _wallet_amount_for_symbol(
            draft["input_symbol"], input_mint or "", asset_refs
        )
        if not amount:
            return None
    return normalize_swap_intent(
        build_swap_intent(
            draft["input_symbol"],
            draft["output_symbol"],
            amount,
            input_mint=input_mint or "",
            output_mint=output_mint or "",
        )
    )


def _latest_pending_swap_intent(
    rows: List[Dict[str, Any]],
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """返回同会话最近未取消/未成功的交易草稿。"""
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        meta = row.get("meta") if isinstance(row, dict) else None
        trade_status = meta.get("trade_status") if isinstance(meta, dict) else None
        if isinstance(trade_status, dict) and trade_status.get("status") == "success":
            return None
        if (
            row.get("role") == "user"
            and classify_swap_follow_up(str(row.get("content") or "")) == "cancel"
        ):
            return None
        structured = _meta_swap_intent(row)
        if structured:
            return structured
        if row.get("role") == "user":
            recovered = _resolve_swap_draft(
                str(row.get("content") or ""), rows[:index], asset_refs
            )
            if recovered:
                return recovered
    return None


def _latest_swap_template_for_output(
    output_symbol: str,
    rows: List[Dict[str, Any]],
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Find the latest prior swap targeting ``output_symbol`` for an explicit repeat.

    Unlike quote/confirm follow-ups, an explicit ``继续买 TOKEN`` starts a new draft and
    may therefore reuse a completed trade. It never guesses an amount or token identity:
    both must be recoverable from a previous structured intent or full user command.
    """
    target = (output_symbol or "").strip().upper()
    if not target:
        return None
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        structured = _meta_swap_intent(row)
        if structured and str(structured.get("output_symbol") or "").upper() == target:
            return structured
        if row.get("role") != "user":
            continue
        recovered = _resolve_swap_draft(
            str(row.get("content") or ""), rows[:index], asset_refs
        )
        if recovered and str(recovered.get("output_symbol") or "").upper() == target:
            return recovered
    return None


def resolve_chat_swap_intent(
    user_message: str,
    history_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """把本轮或多轮交易草稿解析成带精确 mint 的可预览意图。

    - 本轮完整指令优先；
    - “买/购买”可以从同会话最近明确 mint 恢复非核心资产；
    - “查看报价/确认这笔交易”只复用最近未完成草稿；
    - “继续买 TOKEN”只复用此前同一输出资产的完整交易模板；
    - 取消后不会复活旧草稿。
    """
    if not _current_swap_request(user_message):
        return None
    rows = list(history_rows or [])
    direct = parse_solana_swap_intent(user_message)
    if direct:
        return direct
    draft = _resolve_swap_draft(user_message, rows, asset_refs)
    if draft:
        return draft
    repeat = _REPEAT_BUY_FOLLOW_UP.fullmatch((user_message or "").strip())
    if repeat:
        return _latest_swap_template_for_output(
            repeat.group("output_symbol"), rows, asset_refs
        )
    follow_up = classify_swap_follow_up(user_message)
    if follow_up in {"quote", "confirm"}:
        return _latest_pending_swap_intent(rows, asset_refs)
    return None


def resolve_chat_price_alert(
    user_message: str,
    history_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """把明确价格提醒请求变成待用户确认的结构化草稿。"""
    message = _current_price_alert_request(user_message)
    match = _PRICE_ALERT_DRAFT.search(message) or _PRICE_ALERT_DRAFT_EN.search(message)
    if not match:
        return None
    symbol = match.group("symbol").strip().upper()
    mint = _latest_symbol_mint(symbol, list(history_rows or []), asset_refs)
    if not mint:
        return None
    threshold = float(match.group("threshold"))
    if threshold <= 0:
        return None
    direction_raw = match.group("direction").strip().lower()
    direction = (
        "below"
        if direction_raw in {"跌破", "低于", "跌到", "降到"}
        or "below" in direction_raw
        or "under" in direction_raw
        else "above"
    )
    return {
        "action": "price_alert",
        "chain": "solana",
        "symbol": symbol,
        "mint": mint,
        "direction": direction,
        "threshold_usd": threshold,
        "one_shot": True,
    }


def resolve_chat_price_alert_clarification(
    user_message: str,
    history_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """识别缺少明确触发价的提醒请求，交给服务端追问而不是让模型否认能力。"""
    message = _current_price_alert_request(user_message)
    if not message or not _PRICE_ALERT_REQUEST.search(message):
        return None
    # 完整提醒由 resolve_chat_price_alert 生成确认卡，这里只处理缺少价格的请求。
    if _PRICE_ALERT_DRAFT.search(message) or _PRICE_ALERT_DRAFT_EN.search(message):
        return None

    candidates = re.findall(_TOKEN_SYMBOL, message)
    resolved: List[Tuple[str, str]] = []
    seen: set[Tuple[str, str]] = set()
    for candidate in candidates:
        symbol = candidate.strip().upper()
        mint = _latest_symbol_mint(symbol, list(history_rows or []), asset_refs)
        if not mint or (symbol, mint) in seen:
            continue
        seen.add((symbol, mint))
        resolved.append((symbol, mint))
    if len(resolved) != 1:
        return None

    direction: Optional[str] = None
    if _PRICE_ALERT_PULLBACK.search(message):
        direction = "below"
    elif _PRICE_ALERT_RALLY.search(message):
        direction = "above"

    symbol, mint = resolved[0]
    return {
        "action": "price_alert_clarification",
        "chain": "solana",
        "symbol": symbol,
        "mint": mint,
        "direction": direction,
    }
