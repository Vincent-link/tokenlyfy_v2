"""交易助手对话气泡的快捷操作、充值卡片与兑换意图（与前端 Chat 对齐）。"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from hello_agents.trading.schemas import (
    MINT_BY_SYMBOL,
    build_swap_intent,
    normalize_swap_intent,
)

_DEPOSIT_TRIG = re.compile(
    r"充值|二维码|收款|deposit|top\s*up|add\s*funds|展示\s*充值|怎么\s*充|如何\s*充",
    re.I,
)

# 无需 mint 即可安全解析的核心符号；其它资产必须带完整 mint。
_SYM = r"(?:SOL|USDC|USDT|JUP)"
_TOKEN_SYMBOL = r"[A-Za-z0-9._!$-]{1,20}"
_MINT = r"[1-9A-HJ-NP-Za-km-z]{32,44}"

# 自然语言 ExactIn 交易草稿。这里可以接受任意 symbol，但在恢复到精确 mint
# 前绝不生成可执行 swap_intent。数量始终属于输入币，支持“100 个 CATE”。
_CORE_TO_TOKEN_DRAFT = re.compile(
    r"(?:^|[\s，,。；;])(?:我想|请|帮我|直接|现在|重新|再)?\s*"
    r"(?:用|拿|花|把|卖出|改成|改为)\s*(?P<amount>\d+(?:\.\d+)?)\s*"
    r"(?:个|枚|颗)?\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|买|购买|买入)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")",
    re.I,
)
_ALL_TO_TOKEN_DRAFT = re.compile(
    r"(?:^|[\s，,。；;])(?:我想|请|帮我|直接|现在)?\s*(?:把|卖出|兑换|swap|sell)\s*"
    r"(?:"
    r"(?:我)?(?:持有的)?(?:全部|所有(?:的)?|全仓)\s*(?P<input_symbol_1>" + _TOKEN_SYMBOL + r")"
    r"|"
    r"(?P<input_symbol_2>" + _TOKEN_SYMBOL + r")\s*(?:全部(?:持仓)?|全仓|所有(?:的)?)"
    r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|for|卖成)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")",
    re.I,
)
_LABELED_MINT = re.compile(
    r"\bmint\b(?:\s|\*|_)*[:：]\s*[`*_]*(" + _MINT + r")",
    re.I,
)
_QUOTE_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:查看|获取|刷新|重新获取)?(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换)?(?:的)?报价(?:预览)?[。.!！]?$",
    re.I,
)
_CONFIRM_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:确认|继续|执行)(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换|订单)?[。.!！]?$",
    re.I,
)
_CANCEL_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:取消|放弃)(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换|订单)?[。.!！]?$",
    re.I,
)
_NON_EXECUTION_MARKERS = re.compile(
    r"值不值得|能不能买|是否(?:适合|应该)|该不该|建议|分析|评估|风险|为什么",
    re.I,
)
_PRICE_ALERT_DRAFT = re.compile(
    r"(?:帮我|请|我想|给我|设置|新增|创建)?\s*"
    r"(?:监控|盯住|盯着|关注)?\s*(?P<symbol>" + _TOKEN_SYMBOL + r")\s*"
    r"(?:的)?(?:价格)?[，,\s]*"
    r"(?P<direction>跌破|低于|跌到|降到|涨破|高于|涨到|升到)\s*\$?"
    r"(?P<threshold>\d+(?:\.\d+)?)\s*(?:时|后)?\s*(?:提醒我|通知我|提醒|通知)",
    re.I,
)
_PRICE_ALERT_REQUEST = re.compile(r"提醒|通知|监控|盯住|盯着|价格提醒", re.I)
_PRICE_ALERT_PULLBACK = re.compile(r"回调|回落|下跌|跌下来|跌一点|低一点|便宜一点", re.I)
_PRICE_ALERT_RALLY = re.compile(r"反弹|上涨|涨起来|涨一点|突破|冲高", re.I)

# 核心符号 ExactIn（中英常见说法）；任意核心组合均可解析。
_SWAP_GENERIC = re.compile(
    r"(?:"
    r"(?:用|把)\s*(?P<a1>\d+(?:\.\d+)?)\s*(?P<in1>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成)\s*(?P<out1>" + _SYM + r")"
    r"|"
    r"(?:swap|exchange)\s*(?P<a2>\d+(?:\.\d+)?)\s*(?P<in2>" + _SYM + r")\s*"
    r"(?:to|for|→|->)\s*(?P<out2>" + _SYM + r")"
    r"|"
    r"(?P<a3>\d+(?:\.\d+)?)\s*(?P<in3>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|到)\s*(?P<out3>" + _SYM + r")"
    r")",
    re.I,
)

# 两个任意 SPL：双方都必须携带完整 mint。
_MINT_TO_MINT_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,30}?mint\s*[:：]\s*(?P<input_mint>" + _MINT + r")"
    r"[^\n]{0,50}?(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,30}?mint\s*[:：]\s*(?P<output_mint>" + _MINT + r")",
    re.I,
)

# 核心资产与任意 SPL 互换：非核心一侧必须携带完整 mint。
_CORE_TO_MINT_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*(?P<output_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,40}?mint\s*[:：]\s*(?P<output_mint>" + _MINT + r")",
    re.I,
)
_MINT_TO_CORE_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,40}?mint\s*[:：]\s*(?P<input_mint>" + _MINT + r")"
    r"[^\n]{0,50}?(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*(?P<output_symbol>" + _SYM + r")",
    re.I,
)

# Markdown「建议」表：| 操作 | 说明 |
_SUGGEST_TABLE = re.compile(
    r"(?:^|\n)#{0,3}\s*建议[^\n]*\n+"
    r"\|[^\n]*操作[^\n]*\|[^\n]*\n"
    r"\|[-:|\s]+\|\n"
    r"((?:\|[^\n]+\|\n?)+)",
    re.I | re.M,
)

# 编号/项目符号选项：1. xxx / 1) xxx / - xxx
_LIST_OPTION = re.compile(
    r"(?m)^(?:\s*(?:\d+[\.\)、]|[-*•])\s+)(.+?)\s*$",
)

# 兑换金额启发式：0.05 SOL → USDC
_AMT_SWAP = re.compile(
    r"(?P<amt>\d+(?:\.\d+)?)\s*(?P<sym>SOL|USDC|USDT|JUP)",
    re.I,
)
_OUT_SYM = re.compile(r"(?:换(?:成)?|→|->|to)\s*(?P<out>SOL|USDC|USDT|JUP)|(?P<out2>USDC|USDT|JUP|SOL)", re.I)


def _chain_label(chain_id: str) -> str:
    c = (chain_id or "").lower()
    if "solana" in c or c == "solana":
        return "Solana（SOL / SPL）"
    if "eip155:1" in c or c.endswith(":1"):
        return "Ethereum"
    if ":56" in c:
        return "BSC"
    if ":137" in c:
        return "Polygon"
    return "EVM"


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
    text = user_message or ""
    custom = _MINT_TO_MINT_SWAP.search(text)
    if custom:
        return normalize_swap_intent(build_swap_intent(
            custom.group("input_symbol"),
            custom.group("output_symbol"),
            custom.group("amount"),
            input_mint=custom.group("input_mint"),
            output_mint=custom.group("output_mint"),
        ))
    custom = _CORE_TO_MINT_SWAP.search(text)
    if custom:
        return normalize_swap_intent(build_swap_intent(
            custom.group("input_symbol"),
            custom.group("output_symbol"),
            custom.group("amount"),
            output_mint=custom.group("output_mint"),
        ))
    custom = _MINT_TO_CORE_SWAP.search(text)
    if custom:
        return normalize_swap_intent(build_swap_intent(
            custom.group("input_symbol"),
            custom.group("output_symbol"),
            custom.group("amount"),
            input_mint=custom.group("input_mint"),
        ))

    m = _SWAP_GENERIC.search(text)
    if not m:
        return None
    amount = (m.group("a1") or m.group("a2") or m.group("a3") or "").strip()
    inp = (m.group("in1") or m.group("in2") or m.group("in3") or "").strip().upper()
    out = (m.group("out1") or m.group("out2") or m.group("out3") or "").strip().upper()
    return normalize_swap_intent(build_swap_intent(inp, out, amount))


def classify_swap_follow_up(user_message: str) -> Optional[str]:
    """识别只对当前交易草稿有意义的短指令，不让它们落回 LLM 伪执行。"""
    text = re.sub(r"\s+", "", user_message or "")
    if not text or len(text) > 32:
        return None
    if _CANCEL_FOLLOW_UP.fullmatch(text):
        return "cancel"
    if _QUOTE_FOLLOW_UP.fullmatch(text):
        return "quote"
    if _CONFIRM_FOLLOW_UP.fullmatch(text):
        return "confirm"
    return None


def _swap_draft_from_message(user_message: str) -> Optional[Dict[str, str]]:
    """解析尚未解析 mint 的 ExactIn 草稿；风险研判类问题不视为执行指令。"""
    text = user_message or ""
    if _NON_EXECUTION_MARKERS.search(text):
        return None
    all_match = _ALL_TO_TOKEN_DRAFT.search(text)
    if all_match:
        return {
            "amount": "__ALL__",
            "input_symbol": (
                all_match.group("input_symbol_1") or all_match.group("input_symbol_2") or ""
            ).strip().upper(),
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
    # A full SOL swap must retain enough native SOL to sign and pay network fees.
    if sym == "SOL":
        amount -= Decimal("0.01")
        if amount <= 0:
            return None
    rendered = format(amount, "f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _meta_swap_intent(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    meta = row.get("meta") if isinstance(row, dict) else None
    if not isinstance(meta, dict):
        return None
    return normalize_swap_intent(meta.get("swap_intent"))


def _latest_symbol_mint(
    symbol: str,
    rows: List[Dict[str, Any]],
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[str]:
    """从同一会话最近的结构化意图/明确 mint 标签中恢复地址。

    同一条正文出现多个非核心 mint 时拒绝猜测；最终真实 token 元数据仍由
    Jupiter preview 按 exact mint 校验，失败时不会创建订单。
    """
    sym = (symbol or "").strip().upper()
    if not sym:
        return None
    if sym in MINT_BY_SYMBOL:
        return MINT_BY_SYMBOL[sym]

    # 当前钱包快照由服务端链上读取，是非核心持仓代币最可靠的 symbol→mint 来源。
    # 同名多 mint 时必须拒绝猜测，不能退回模型正文挑一个地址。
    matching_refs = {
        str(ref.get("mint") or "").strip()
        for ref in list(asset_refs or [])
        if isinstance(ref, dict)
        and str(ref.get("symbol") or "").strip().upper() == sym
        and re.fullmatch(_MINT, str(ref.get("mint") or "").strip())
    }
    if matching_refs:
        return next(iter(matching_refs)) if len(matching_refs) == 1 else None

    for row in reversed(rows):
        structured = _meta_swap_intent(row)
        if structured:
            if structured.get("input_symbol") == sym:
                return str(structured.get("input_mint") or "") or None
            if structured.get("output_symbol") == sym:
                return str(structured.get("output_mint") or "") or None

        content = str(row.get("content") or "")
        if not re.search(rf"(?<![A-Za-z0-9]){re.escape(sym)}(?![A-Za-z0-9])", content, re.I):
            continue
        labeled = list(dict.fromkeys(_LABELED_MINT.findall(content)))
        non_core = [mint for mint in labeled if mint not in set(MINT_BY_SYMBOL.values())]
        if len(non_core) == 1:
            return non_core[0]
    return None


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
    amount = draft["amount"]
    if amount == "__ALL__":
        amount = _wallet_amount_for_symbol(draft["input_symbol"], input_mint or "", asset_refs)
        if not amount:
            return None
    return normalize_swap_intent(build_swap_intent(
        draft["input_symbol"],
        draft["output_symbol"],
        amount,
        input_mint=input_mint or "",
        output_mint=output_mint or "",
    ))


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
        if row.get("role") == "user" and classify_swap_follow_up(str(row.get("content") or "")) == "cancel":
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
    - 取消后不会复活旧草稿。
    """
    rows = list(history_rows or [])
    direct = parse_solana_swap_intent(user_message)
    if direct:
        return direct
    draft = _resolve_swap_draft(user_message, rows, asset_refs)
    if draft:
        return draft
    follow_up = classify_swap_follow_up(user_message)
    if follow_up in {"quote", "confirm"}:
        return _latest_pending_swap_intent(rows, asset_refs)
    return None


def asset_refs_from_wallet_snapshot(snapshot: Any) -> List[Dict[str, str]]:
    """把画像中的嵌套钱包持仓快照压成可信的 symbol/mint 引用。"""
    refs: List[Dict[str, str]] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            symbol = str(value.get("symbol") or "").strip().upper()
            mint = str(value.get("mint") or "").strip()
            amount = str(value.get("amount_human") or "").strip()
            if symbol and (amount or re.fullmatch(_MINT, mint)):
                ref = {"symbol": symbol}
                if re.fullmatch(_MINT, mint):
                    ref["mint"] = mint
                if amount:
                    ref["amount"] = amount
                refs.append(ref)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(snapshot)
    unique = {(row["symbol"], row.get("mint", "")): row for row in refs}
    return list(unique.values())


def resolve_chat_price_alert(
    user_message: str,
    history_rows: Optional[List[Dict[str, Any]]] = None,
    *,
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """把明确价格提醒请求变成待用户确认的结构化草稿。"""
    match = _PRICE_ALERT_DRAFT.search(user_message or "")
    if not match:
        return None
    symbol = match.group("symbol").strip().upper()
    mint = _latest_symbol_mint(symbol, list(history_rows or []), asset_refs)
    if not mint:
        return None
    threshold = float(match.group("threshold"))
    if threshold <= 0:
        return None
    direction_raw = match.group("direction")
    direction = "below" if direction_raw in {"跌破", "低于", "跌到", "降到"} else "above"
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
    message = (user_message or "").strip()
    if not message or not _PRICE_ALERT_REQUEST.search(message):
        return None
    # 完整提醒由 resolve_chat_price_alert 生成确认卡，这里只处理缺少价格的请求。
    if _PRICE_ALERT_DRAFT.search(message):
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
            if isinstance(trade_status, dict) and trade_status.get("status") == "success":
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


def _normalize_quick_actions(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for i, item in enumerate(raw[:6]):
        if isinstance(item, str):
            label = item.strip()
            if not label:
                continue
            if not label.startswith("✨"):
                label = f"✨ {label}"
            out.append(
                {
                    "id": f"suggest_{i}",
                    "label": label,
                    "kind": "message",
                    "message": item.strip().lstrip("✨ ").strip(),
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("操作") or "").strip()
        if not label:
            continue
        if not label.startswith("✨"):
            label = f"✨ {label}"
        kind = str(item.get("kind") or "message").strip().lower()
        if kind not in ("navigate", "message", "deposit"):
            kind = "message"
        sid = str(item.get("id") or f"suggest_{i}").strip() or f"suggest_{i}"
        row: Dict[str, Any] = {"id": sid, "label": label, "kind": kind}
        if kind == "navigate":
            row["target"] = str(item.get("target") or "portfolio").strip() or "portfolio"
        elif kind == "message":
            msg = str(item.get("message") or item.get("说明") or "").strip()
            if not msg:
                msg = label.lstrip("✨ ").strip()
            if not msg:
                continue
            row["message"] = msg
        out.append(row)
    return out


def _short_label(text: str, max_len: int = 22) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"[*_`#]+", "", t)
    t = re.split(r"[（(。；;\n]", t, maxsplit=1)[0].strip() or t
    if len(t) > max_len:
        t = t[: max_len - 1] + "…"
    return t


_ACTIONABLE_HINT = re.compile(
    r"换|兑|查|看|展示|充值|分析|清理|关注|买入|配置|自定义|报价|组合|余额|"
    r"portfolio|deposit|swap|usdc|usdt|sol|jup",
    re.I,
)

_NON_ACTION_PREFIX = re.compile(
    r"^(✨\s*)?(不要|别|禁止|直接忽略|无法|没有|流动性|已归零|粉尘|定义|含义|因为|所以)",
)


def _is_actionable_chip(row: Dict[str, Any]) -> bool:
    """只保留用户可点的下一步动作，过滤分析原文摘抄。"""
    if not isinstance(row, dict):
        return False
    kind = str(row.get("kind") or "message").lower()
    if kind in ("navigate", "deposit"):
        return True
    label = str(row.get("label") or "").strip()
    msg = str(row.get("message") or "").strip()
    blob = f"{label} {msg}"
    if not label:
        return False
    # 摘抄分析句、Markdown 碎片、过长粘贴
    if "**" in blob or "```" in blob:
        return False
    if len(msg) > 72 or len(label) > 36:
        return False
    if label.count("…") or label.endswith("..."):
        return False
    if _NON_ACTION_PREFIX.search(label.lstrip("✨ ").strip()):
        return False
    if not _ACTIONABLE_HINT.search(blob):
        return False
    return True


def _filter_actionable(actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [a for a in actions if _is_actionable_chip(a)][:4]


def _option_to_action(raw: str, index: int) -> Optional[Dict[str, Any]]:
    """仅识别明确可执行选项；不把普通分析句子变成 chip。"""
    line = (raw or "").strip()
    line = re.sub(r"[*_`]+", "", line).strip()
    if not line or len(line) < 2:
        return None
    lower = line.lower()

    if "充值" in line or "二维码" in lower or "deposit" in lower:
        return {
            "id": f"opt_{index}",
            "label": "✨ 展示充值二维码",
            "kind": "deposit",
        }
    if "投资组合" in line or "查看持仓" in line or "portfolio" in lower:
        return {
            "id": f"opt_{index}",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        }
    if "自定义" in line and any(k in line for k in ("金额", "数量", "多少")):
        return {
            "id": f"opt_{index}",
            "label": "✨ 自定义金额",
            "kind": "message",
            "message": "我想自定义兑换金额，请按我说的数量报价",
        }

    amt_m = _AMT_SWAP.search(line)
    if amt_m and any(k in line for k in ("换", "兑", "swap", "→", "->")):
        amt = amt_m.group("amt")
        inp = amt_m.group("sym").upper()
        out = "USDC" if inp == "SOL" else "SOL"
        om = re.search(r"(?:换(?:成)?|→|->|to)\s*(SOL|USDC|USDT|JUP)", line, re.I)
        if om:
            out = om.group(1).upper()
        if inp == out:
            out = "USDC" if inp == "SOL" else "SOL"
        return {
            "id": f"opt_{index}",
            "label": f"✨ 用 {amt} {inp} 换 {out}",
            "kind": "message",
            "message": f"用 {amt} {inp} 换 {out}",
        }

    # 显式「帮我/请…」类短指令
    if re.match(r"^(请|帮我|我想|我要)", line) and _ACTIONABLE_HINT.search(line) and len(line) <= 40:
        return {
            "id": f"opt_{index}",
            "label": f"✨ {_short_label(line)}",
            "kind": "message",
            "message": line,
        }
    return None


def _parse_list_options(text: str) -> List[Dict[str, Any]]:
    """只从「可选金额/请选择」等决策段落解析 chips，避免扫到分析要点列表。"""
    body = text or ""
    m = re.search(
        r"(?:可选方案|可选金额|兑换方案|金额选项|你可以选择|请选择(?:金额|数量)?|想兑换多少)[^\n]*\n([\s\S]{0,800})",
        body,
        re.I,
    )
    if not m:
        # 无明确决策段时，仅当全文出现「用 x SOL 换」编号项才解析
        if not re.search(r"(?m)^\s*\d+[\.\)、]\s*.*(?:换|兑|swap).*(?:SOL|USDC|USDT|JUP)", body, re.I):
            return []
        focus = body
    else:
        focus = m.group(1)

    actions: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw in _LIST_OPTION.findall(focus):
        row = _option_to_action(raw, len(actions))
        if not row or not _is_actionable_chip(row):
            continue
        key = str(row.get("message") or row.get("label") or "")
        if key in seen:
            continue
        seen.add(key)
        actions.append(row)
        if len(actions) >= 4:
            break
    return actions


def _map_suggest_table_row(op: str, desc: str, index: int) -> Optional[Dict[str, Any]]:
    """把「建议」表操作列映射成可执行意图，跳过「不要/忽略」类非动作。"""
    op_clean = re.sub(r"[*_`✅❌]+", "", (op or "")).strip()
    if not op_clean or _NON_ACTION_PREFIX.search(op_clean):
        return None
    lower = op_clean.lower()
    if "充值" in op_clean:
        return {"id": f"suggest_{index}", "label": "✨ 展示充值二维码", "kind": "deposit"}
    if "组合" in op_clean or "持仓" in op_clean:
        return {
            "id": f"suggest_{index}",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        }
    if any(k in op_clean for k in ("换入 USDC", "换成 USDC", "换 USDC", "买点 USDC")):
        return {
            "id": f"suggest_{index}",
            "label": "✨ 换一点 USDC",
            "kind": "message",
            "message": "用 0.05 SOL 换 USDC",
        }
    if "清理" in op_clean or "归零" in op_clean or "粉尘" in op_clean:
        return {
            "id": f"suggest_{index}",
            "label": "✨ 查看核心资产",
            "kind": "message",
            "message": "请只列出我有价值的核心持仓（SOL/USDC/JUP 等）",
        }
    if "关注" in op_clean and "JUP" in op_clean.upper():
        return {
            "id": f"suggest_{index}",
            "label": "✨ 了解一下 JUP",
            "kind": "message",
            "message": "帮我简单分析一下 JUP，值不值得小额配置",
        }
    if "换" in op_clean or "兑" in op_clean or "swap" in lower:
        msg = desc.strip() if desc and len(desc) <= 60 else op_clean
        if "USDC" in op_clean.upper() or "USDC" in (desc or "").upper():
            msg = "用 0.05 SOL 换 USDC"
        return {
            "id": f"suggest_{index}",
            "label": f"✨ {_short_label(op_clean)}",
            "kind": "message",
            "message": msg if _ACTIONABLE_HINT.search(msg) else f"请帮我：{op_clean}",
        }
    if _ACTIONABLE_HINT.search(op_clean) and not _NON_ACTION_PREFIX.search(op_clean):
        return {
            "id": f"suggest_{index}",
            "label": f"✨ {_short_label(op_clean)}",
            "kind": "message",
            "message": f"请帮我：{op_clean}",
        }
    return None


def _parse_suggest_table(text: str) -> List[Dict[str, Any]]:
    """从 Markdown「建议」表解析可点击 chips（仅 ## 建议，不含最佳做法等说明表）。"""
    m = _SUGGEST_TABLE.search(text or "")
    if not m:
        return []
    # 标题若是「最佳做法」等说明性段落，上游正则已要求含「建议」
    actions: List[Dict[str, Any]] = []
    for line in m.group(1).strip().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 1:
            continue
        op = cells[0].strip()
        desc = cells[1].strip() if len(cells) > 1 else ""
        if not op or op in ("操作", "---", ":---", ":---:"):
            continue
        if set(op) <= {"-", ":"}:
            continue
        row = _map_suggest_table_row(op, desc, len(actions))
        if row and _is_actionable_chip(row):
            actions.append(row)
        if len(actions) >= 4:
            break
    return actions


def fallback_follow_up_actions(
    user_message: str,
    assistant_reply: str,
) -> List[Dict[str, Any]]:
    """无合格结构化建议时的语境兜底：始终给可行下一步。"""
    u = (user_message or "").strip()
    r = (assistant_reply or "").strip()
    blob = f"{u}\n{r}".lower()

    if any(k in blob for k in ("归零", "粉尘", "垃圾币", "airdrop", "无价值", "流动性极差", "不要授权")):
        return [
            {
                "id": "core_assets",
                "label": "✨ 查看核心资产",
                "kind": "message",
                "message": "请只列出我有价值的核心持仓（SOL/USDC/JUP 等）",
            },
            {
                "id": "swap_usdc",
                "label": "✨ 换一点 USDC",
                "kind": "message",
                "message": "用 0.05 SOL 换 USDC",
            },
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
            {"id": "deposit_qr", "label": "✨ 展示充值二维码", "kind": "deposit"},
        ]

    if any(k in r for k in ("多少", "金额", "数量", "选一", "可选", "想兑换多少")) and any(
        k in blob for k in ("换", "兑", "swap", "usdc", "sol")
    ):
        return [
            {
                "id": "amt_005",
                "label": "✨ 用 0.05 SOL 换 USDC",
                "kind": "message",
                "message": "用 0.05 SOL 换 USDC",
            },
            {
                "id": "amt_01",
                "label": "✨ 用 0.1 SOL 换 USDC",
                "kind": "message",
                "message": "用 0.1 SOL 换 USDC",
            },
            {
                "id": "amt_custom",
                "label": "✨ 自定义金额",
                "kind": "message",
                "message": "我想自定义兑换金额",
            },
            {"id": "deposit_qr", "label": "✨ 展示充值二维码", "kind": "deposit"},
        ]

    if any(k in blob for k in ("余额", "持仓", "组合", "portfolio", "分析")):
        return [
            {
                "id": "refresh_bal",
                "label": "✨ 查看最新余额",
                "kind": "message",
                "message": "请查询我的最新链上余额",
            },
            {
                "id": "analyze",
                "label": "✨ 继续分析持仓",
                "kind": "message",
                "message": "请根据我的持仓再给一些配置建议",
            },
            {
                "id": "swap_hint",
                "label": "✨ 换一点 USDC",
                "kind": "message",
                "message": "用 0.05 SOL 换 USDC",
            },
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
        ]

    if any(k in blob for k in ("充值", "二维码", "deposit", "收款")):
        return [
            {"id": "deposit_qr", "label": "✨ 展示充值二维码", "kind": "deposit"},
            {
                "id": "check_bal",
                "label": "✨ 充值后查余额",
                "kind": "message",
                "message": "请查询我的最新链上余额",
            },
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
        ]

    return [
        {
            "id": "bal",
            "label": "✨ 查看余额",
            "kind": "message",
            "message": "请查询我的最新链上余额",
        },
        {
            "id": "swap",
            "label": "✨ 兑换 SOL/USDC",
            "kind": "message",
            "message": "我想兑换 SOL 和 USDC，请帮我报价",
        },
        {"id": "deposit_qr", "label": "✨ 展示充值二维码", "kind": "deposit"},
        {
            "id": "portfolio",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        },
    ]


def _profile_sol_balance(profile: Any) -> Optional[float]:
    """从服务端钱包快照提取原生 SOL；无法确认时返回 None，绝不猜测可交易金额。"""
    snapshot = getattr(profile, "wallet_tokens_snapshot", None) if profile else None

    def walk(value: Any) -> Optional[float]:
        if isinstance(value, dict):
            symbol = str(value.get("symbol") or "").upper()
            kind = str(value.get("kind") or "").lower()
            if symbol == "SOL" and kind in ("", "native"):
                raw = value.get("amount_human")
                try:
                    return float(str(raw).replace(",", ""))
                except (TypeError, ValueError):
                    pass
            for child in value.values():
                found = walk(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = walk(child)
                if found is not None:
                    return found
        return None

    return walk(snapshot)


def build_safe_follow_up_actions(
    *,
    user_message: str,
    assistant_reply: str,
    profile: Any = None,
    swap_intent: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """确定性生成 2～3 个上下文动作；交易金额只基于已确认余额。"""
    blob = f"{user_message}\n{assistant_reply}".lower()
    sol_balance = _profile_sol_balance(profile)
    spendable_sol = max(0.0, (sol_balance or 0.0) - 0.01)

    if any(key in blob for key in ("候选资产", "发现资产", "热门资产", "优质资产", "自然交易分")):
        return [
            {"id": "compare_candidates", "label": "✨ 比较候选资产", "kind": "message", "message": "请比较本轮候选资产的流动性、持仓集中度和市场风险"},
            {"id": "explain_metrics", "label": "✨ 解释筛选指标", "kind": "message", "message": "请解释这些候选资产的筛选指标分别代表什么"},
            {"id": "open_discover", "label": "✨ 打开发现资产", "kind": "navigate", "target": "discover"},
        ]

    if any(key in blob for key in ("mint:", "mint：", "技术检查", "合约权限")):
        return [
            {"id": "inspect_risk", "label": "✨ 查看完整检查", "kind": "message", "message": "请继续说明这个资产的权限、流动性和持仓集中风险"},
            {"id": "market_risk", "label": "✨ 分析市场风险", "kind": "message", "message": "请单独分析这个资产的价格波动和退出流动性风险"},
            {"id": "open_discover", "label": "✨ 返回候选资产", "kind": "navigate", "target": "discover"},
        ]

    if swap_intent or any(key in blob for key in ("兑换", "swap", "查看报价", "交易报价")):
        actions: List[Dict[str, Any]] = [
            {"id": "check_balance", "label": "✨ 核对可用余额", "kind": "message", "message": "请查询我的最新余额并核对可交易金额"},
            {"id": "portfolio", "label": "✨ 查看投资组合", "kind": "navigate", "target": "portfolio"},
        ]
        if spendable_sol >= 0.001:
            amount = min(spendable_sol * 0.25, 0.1)
            amount = int(amount * 1_000_000) / 1_000_000
            actions.insert(0, {
                "id": "safe_swap_amount",
                "label": f"✨ 用 {amount:g} SOL",
                "kind": "message",
                "message": f"用 {amount:g} SOL 换 USDC，请先报价",
            })
        elif sol_balance is not None:
            actions.insert(0, {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"})
        return actions[:3]

    if any(key in blob for key in ("gas", "手续费", "充值", "补充 sol", "sol 不足", "sol不足")):
        return [
            {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"},
            {"id": "check_balance", "label": "✨ 查询最新余额", "kind": "message", "message": "请查询我的最新链上余额"},
            {"id": "portfolio", "label": "✨ 查看投资组合", "kind": "navigate", "target": "portfolio"},
        ]

    if any(key in blob for key in ("余额", "持仓", "投资组合", "portfolio")):
        return [
            {"id": "refresh_balance", "label": "✨ 刷新链上余额", "kind": "message", "message": "请查询我的最新链上余额"},
            {"id": "analyze_holdings", "label": "✨ 分析持仓风险", "kind": "message", "message": "请根据当前持仓分析集中度、流动性和 SOL Gas 风险"},
            {"id": "open_discover", "label": "✨ 发现候选资产", "kind": "navigate", "target": "discover"},
        ]

    return [
        {"id": "discover", "label": "✨ 发现候选资产", "kind": "navigate", "target": "discover"},
        {"id": "balance", "label": "✨ 查看链上余额", "kind": "message", "message": "请查询我的最新链上余额"},
        {"id": "portfolio", "label": "✨ 查看投资组合", "kind": "navigate", "target": "portfolio"},
    ]


def extract_follow_up_actions_from_assistant_reply(
    reply: str,
    *,
    user_message: str = "",
    ensure: bool = False,
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    从助手正文提取建议表或金额选项列表。
    默认不做固定规则兜底（chips 应由 LLM 按上下文生成）。
    """
    text = (reply or "").strip()
    actions = _filter_actionable(_parse_suggest_table(text))
    if not actions:
        actions = _filter_actionable(_parse_list_options(text))
    if ensure and not actions:
        # 仅作最后兜底；正常路径应走 generate_contextual_follow_up_actions
        actions = fallback_follow_up_actions(user_message, text)
    return text.strip(), actions


def resolve_follow_up_actions(
    *,
    user_message: str,
    assistant_reply_raw: str,
    history: Optional[List[Dict[str, str]]] = None,
    use_llm: bool = True,
) -> Tuple[str, List[Dict[str, Any]], str]:
    """
    返回 (对用户可见正文, quick_actions, source)。
    优先：独立 LLM 分析上下文；其次：回复中的建议表或金额列表；不再用固定菜单。
    """
    from .follow_up_suggestions import generate_contextual_follow_up_actions

    text = (assistant_reply_raw or "").strip()
    text, embedded = extract_follow_up_actions_from_assistant_reply(
        text, user_message=user_message, ensure=False
    )

    llm_result = generate_contextual_follow_up_actions(
        user_message=user_message,
        assistant_reply=text,
        history=history,
        use_llm=use_llm,
    )
    suggestions = _filter_actionable(list(llm_result.get("suggestions") or []))
    source = str(llm_result.get("source") or "empty")

    if len(suggestions) < 2 and embedded:
        suggestions = embedded
        source = "embedded"

    return text, suggestions, source


def compute_trading_chat_ui(
    profile: Any,
    user_message: str,
    *,
    assistant_reply: Optional[str] = None,
    quick_actions: Optional[List[Dict[str, Any]]] = None,
    swap_intent: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """返回 quick_actions、deposit_card、swap_intent（与画像/消息绑定）。

    quick_actions：优先使用调用方传入（通常已由 LLM 生成）；否则从回复提取且不固定兜底。
    """
    out: Dict[str, Any] = {
        "quick_actions": [],
        "deposit_card": None,
        "swap_intent": None,
    }
    swap = normalize_swap_intent(swap_intent) if swap_intent else parse_solana_swap_intent(user_message)
    if swap:
        out["swap_intent"] = swap

    if quick_actions is not None:
        out["quick_actions"] = list(quick_actions)
    elif assistant_reply:
        _, actions = extract_follow_up_actions_from_assistant_reply(
            assistant_reply,
            user_message=user_message,
            ensure=False,
        )
        out["quick_actions"] = actions

    rows = list(getattr(profile, "wallet_connections", None) or []) if profile else []
    if user_wants_deposit_card(user_message) and rows:
        dep = pick_deposit_address(rows)
        if dep:
            out["deposit_card"] = dep
    return out
