"""Chat UI action parser policy."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple
from hello_agents.trading.schemas import (
    MINT_BY_SYMBOL,
    build_swap_intent,
    normalize_swap_intent,
)

from .intents import (
    classify_swap_follow_up,
    parse_solana_swap_intent,
    pick_deposit_address,
    user_wants_deposit_card,
)
from .patterns import (
    _ACTIONABLE_HINT,
    _GENERIC_ACTION_TEXT,
    _LIST_OPTION,
    _MINT,
    _NON_ACTION_PREFIX,
    _SUGGEST_TABLE,
    _TRADE_ACTION_HINT,
    _UNRESOLVED_ACTION_SLOT,
    _VAGUE_TRADE_AMOUNT,
)
from .reply_contract import (
    strip_inline_action_section,
)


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
            row = {
                "id": f"suggest_{i}",
                "label": label,
                "kind": "message",
                "message": item.strip().lstrip("✨ ").strip(),
            }
            if _is_actionable_chip(row):
                out.append(row)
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
            row["target"] = (
                str(item.get("target") or "portfolio").strip() or "portfolio"
            )
        elif kind == "message":
            msg = str(item.get("message") or item.get("说明") or "").strip()
            if not msg:
                msg = label.lstrip("✨ ").strip()
            if not msg:
                continue
            row["message"] = msg
        description = str(item.get("description") or "").strip()
        if description:
            row["description"] = description[:240]
        if _is_actionable_chip(row):
            out.append(row)
    return out


def _short_label(text: str, max_len: int = 22) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    t = re.sub(r"[*_`#]+", "", t)
    t = re.split(r"[（(。；;\n]", t, maxsplit=1)[0].strip() or t
    if len(t) > max_len:
        t = t[: max_len - 1] + "…"
    return t


def _has_unresolved_action_slot(value: Any) -> bool:
    return bool(_UNRESOLVED_ACTION_SLOT.search(str(value or "").strip()))


def _is_generic_action_text(value: Any) -> bool:
    text = re.sub(r"^[✨✅➡️👉🧭]\s*", "", str(value or "").strip())
    return bool(_GENERIC_ACTION_TEXT.fullmatch(text))


def _is_actionable_chip(row: Dict[str, Any]) -> bool:
    """只保留用户可点的下一步动作，过滤分析原文摘抄。"""
    if not isinstance(row, dict):
        return False
    kind = str(row.get("kind") or "message").lower()
    label = str(row.get("label") or "").strip()
    msg = str(row.get("message") or "").strip()
    description = str(row.get("description") or "").strip()
    blob = f"{label} {msg} {description}"
    if not label:
        return False
    # 摘抄分析句、Markdown 碎片、过长粘贴
    if "**" in blob or "```" in blob:
        return False
    if len(msg) > 180 or len(label) > 80:
        return False
    if label.count("…") or label.endswith("..."):
        return False
    if (
        _has_unresolved_action_slot(blob)
        or _is_generic_action_text(label)
        or _is_generic_action_text(msg)
    ):
        return False
    if kind == "navigate":
        return str(row.get("target") or "").strip() in {"portfolio", "discover"}
    if kind == "deposit":
        return True
    if _NON_ACTION_PREFIX.search(label.lstrip("✨ ").strip()):
        return False
    if not _ACTIONABLE_HINT.search(blob):
        return False
    exact_mints = set(re.findall(_MINT, blob))
    explains_metrics = bool(
        re.search(r"(?:解释|说明).*(?:指标|概念|含义|机制|流程)", blob, re.I)
    )
    # 比较和单币风险动作会直接发起下一轮链上查询，因此必须
    # 把完整 mint 随动作携带，不允许下一轮再凭同名 symbol 猜测。
    if re.search(r"比较|对比", blob) and len(exact_mints) < 2:
        return False
    if (
        re.search(r"风险|安全|权限|流动性|持仓集中|退出", blob)
        and not explains_metrics
        and len(exact_mints) < 1
    ):
        return False
    # 余额/持仓动作若没有快照里的精确数量和 mint，就只是一个
    # 泛化提示；没有证据时应使用“查看投资组合”导航入口。
    if re.search(r"余额|持仓", blob) and not explains_metrics:
        if not exact_mints or not re.search(r"\d+(?:\.\d+)?", blob):
            return False
    # 一条会重新发给 Agent 的交易指令必须已经是完整 ExactIn 意图。报价/确认
    # 控件是例外，它们只定位当前结构化交易卡，不创建或签署新交易。
    if _TRADE_ACTION_HINT.search(msg):
        if _VAGUE_TRADE_AMOUNT.search(blob):
            return False
        if classify_swap_follow_up(msg) not in {
            "quote",
            "confirm",
        } and not parse_solana_swap_intent(msg):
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
    exact_swap = parse_solana_swap_intent(line)
    if exact_swap is None and any(k in line for k in ("换", "兑", "swap", "→", "->")):
        # 输出币只取交易方向符号后的第一个核心资产。否则
        # “保留大部分 SOL”这类说明会把 SOL→USDC 误读为 SOL→SOL。
        directional = re.search(
            r"(?P<amount>\d+(?:\.\d+)?)\s*(?P<input>SOL|USDC|USDT|JUP)"
            r"\s*(?:换(?:成|为)?|兑换(?:成|为)?|→|->|to)\s*"
            r"(?:约\s*\$?\d+(?:\.\d+)?\s*)?"
            r"(?P<output>SOL|USDC|USDT|JUP)\b",
            line,
            re.I,
        )
        if directional:
            exact_swap = normalize_swap_intent(
                build_swap_intent(
                    directional.group("input"),
                    directional.group("output"),
                    directional.group("amount"),
                )
            )
    if exact_swap:
        amt = exact_swap["amount"]
        inp = exact_swap["input_symbol"]
        out = exact_swap["output_symbol"]
        input_identity = f"{inp}（mint: {exact_swap['input_mint']}）"
        output_identity = f"{out}（mint: {exact_swap['output_mint']}）"
        return {
            "id": f"opt_{index}",
            "label": f"✨ 用 {amt} {inp} 换 {out}",
            "description": f"{input_identity} → {output_identity}",
            "kind": "message",
            "message": f"用 {amt} {input_identity} 换 {output_identity}",
        }

    # 显式「帮我/请…」类短指令
    if (
        re.match(r"^(请|帮我|我想|我要)", line)
        and _ACTIONABLE_HINT.search(line)
        and len(line) <= 40
    ):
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
        if not re.search(
            r"(?m)^\s*\d+[\.\)、]\s*.*(?:换|兑|swap).*(?:SOL|USDC|USDT|JUP)", body, re.I
        ):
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
        return {
            "id": f"suggest_{index}",
            "label": "✨ 展示充值二维码",
            "kind": "deposit",
        }
    if "组合" in op_clean or "持仓" in op_clean:
        return {
            "id": f"suggest_{index}",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        }
    if "清理" in op_clean or "归零" in op_clean or "粉尘" in op_clean:
        return {
            "id": f"suggest_{index}",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        }
    if "关注" in op_clean and "JUP" in op_clean.upper():
        jup_mint = MINT_BY_SYMBOL["JUP"]
        return {
            "id": f"suggest_{index}",
            "label": "✨ 查看 JUP 风险",
            "description": f"JUP mint {jup_mint}",
            "kind": "message",
            "message": f"请检查 JUP（mint: {jup_mint}）的权限、流动性、持仓集中度和退出风险",
        }
    if "换" in op_clean or "兑" in op_clean or "swap" in lower:
        msg = desc.strip() if desc and len(desc) <= 120 else op_clean
        exact_swap = parse_solana_swap_intent(msg) or parse_solana_swap_intent(op_clean)
        if exact_swap is None:
            return None
        amount = exact_swap["amount"]
        input_symbol = exact_swap["input_symbol"]
        output_symbol = exact_swap["output_symbol"]
        input_identity = f"{input_symbol}（mint: {exact_swap['input_mint']}）"
        output_identity = f"{output_symbol}（mint: {exact_swap['output_mint']}）"
        return {
            "id": f"suggest_{index}",
            "label": f"✨ 用 {amount} {input_symbol} 换 {output_symbol}",
            "description": f"{input_identity} → {output_identity}",
            "kind": "message",
            "message": f"用 {amount} {input_identity} 换 {output_identity}",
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
    """无结构化实体时只提供不会猜币种或金额的确定性入口。"""
    blob = f"{user_message or ''}\n{assistant_reply or ''}".lower()
    actions: List[Dict[str, Any]] = []
    if any(k in blob for k in ("充值", "二维码", "deposit", "收款", "gas", "网络费")):
        actions.append(
            {"id": "deposit_qr", "label": "✨ 展示充值二维码", "kind": "deposit"}
        )
    actions.extend(
        [
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
            {
                "id": "open_discover",
                "label": "✨ 打开发现资产",
                "kind": "navigate",
                "target": "discover",
            },
        ]
    )
    return actions[:3]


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
    return strip_inline_action_section(text), actions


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
    from ..follow_up_suggestions import generate_contextual_follow_up_actions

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


async def aresolve_follow_up_actions(
    *,
    user_message: str,
    assistant_reply_raw: str,
    history: Optional[List[Dict[str, Any]]] = None,
    use_llm: bool = True,
) -> Tuple[str, List[Dict[str, Any]], str]:
    """Native async variant of resolve_follow_up_actions."""
    from ..follow_up_suggestions import plan_contextual_follow_up_actions

    text = (assistant_reply_raw or "").strip()
    text, embedded = extract_follow_up_actions_from_assistant_reply(
        text, user_message=user_message, ensure=False
    )

    llm_result = await plan_contextual_follow_up_actions(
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
    swap = (
        normalize_swap_intent(swap_intent)
        if swap_intent
        else parse_solana_swap_intent(user_message)
    )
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
