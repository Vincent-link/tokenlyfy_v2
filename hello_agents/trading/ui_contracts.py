"""Domain-owned UI output contracts free of FastAPI/API transport dependencies."""

from __future__ import annotations

import re
from typing import List


_UI_SURFACE_MARKER = re.compile(
    r"报价气泡|报价卡(?:片)?|交易卡(?:片)?|查看报价|确认交易|下方(?:的)?卡片",
    re.I,
)

_UI_ACTION_MARKER = re.compile(
    r"点击|请点|先点|再点|点开|打开|按下|核对|确认无误|签名(?:上链)?|唤起(?:钱包)?",
    re.I,
)

_UI_NEGATION_MARKER = re.compile(
    r"没有|未生成|不存在|不会(?:出现|显示)|无法(?:点击|签名)|尚未",
    re.I,
)

_CHAT_QUOTE_ASSURANCE = re.compile(
    r"[（(]\s*实际到账以(?:当前)?对话内报价为准\s*[）)]|"
    r"实际到账以(?:当前)?对话内报价为准",
    re.I,
)

_DEPOSIT_UI_MARKER = re.compile(
    r"展示\s*充值\s*二维码|充值二维码|打开\s*(?:SOL\s*)?充值(?:卡|页面)",
    re.I,
)

_GAS_OR_DEPOSIT_CONTEXT = re.compile(
    r"充值|转入\s*SOL|补充(?:一点|点)?\s*SOL|多留(?:一点|点)?\s*SOL|"
    r"SOL\s*(?:余额)?\s*(?:不足|太少|不够|偏紧)|"
    r"(?:Gas|网络费|手续费).{0,20}(?:不足|不够|偏紧|缺少|没钱|"
    r"预留|保留|留够|准备|储备)|"
    r"(?:预留|保留|留够|准备|储备).{0,12}(?:足够(?:的)?)?\s*"
    r"(?:SOL|Gas|网络费|手续费)",
    re.I,
)

_UNVERIFIED_FEE_RESERVE_LINE = re.compile(
    r"(?=.*(?:Gas|网络费|手续费|账户创建费))"
    r"(?=.*(?:至少|预留|保留|留有|留|准备|建议|需要|确保))"
    r"(?=.*\d+(?:\.\d+)?(?:\s*(?:-|~|～|至|到)\s*\d+(?:\.\d+)?)?\s*"
    r"(?:SOL|USDC|USDT|JUP))",
    re.I,
)

_INLINE_ACTION_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*)?\s*"
    r"(?:下一步(?:你可以|建议|可选操作)?|推荐动作|推荐操作|接下来(?:你可以|建议)?)"
    r"\s*[：:]?\s*(?:\*\*)?\s*(?P<rest>.*)$",
    re.I,
)

_INLINE_ACTION_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)、])\s+.+$")


def _sanitize_unverified_fee_reserve_claims(text: str) -> str:
    """删除没有结构化费用证据支持的固定 SOL 储备建议。

    钱包余额中的 ``0.01 SOL`` 不会被改写；只有同时包含费用语义、建议语义和
    固定数值的行才会被替换。它也会拦截把 USDC/USDT/JUP 错当成 Solana Gas
    储备的建议。真实费用应由交易预览和钱包确认页提供。
    """

    safe_line = (
        "需要额外 SOL 支付网络费和可能的账户创建费，"
        "具体金额以交易预览和钱包确认页为准。"
    )
    kept: List[str] = []
    inserted = False
    for line in str(text or "").splitlines():
        if not _UNVERIFIED_FEE_RESERVE_LINE.search(line):
            kept.append(line)
            continue
        if inserted:
            continue
        prefix_match = re.match(r"^(\s*(?:[-*•]|\d+[.、)）])\s*)", line)
        prefix = prefix_match.group(1) if prefix_match else ""
        kept.append(f"{prefix}{safe_line}")
        inserted = True
    return "\n".join(kept)


def enforce_reply_ui_contract(
    reply: str,
    *,
    has_swap_card: bool,
    allow_deposit_guidance: bool = True,
    allow_trade_guidance: bool = True,
) -> str:
    """让回答中声称存在的交易控件与实际返回的结构化 UI 保持一致。"""
    text = _sanitize_unverified_fee_reserve_claims(str(reply or "")).strip()
    if not text:
        return text

    if not has_swap_card:
        text = _CHAT_QUOTE_ASSURANCE.sub("（仅为估算，不是可执行报价）", text)
    kept: List[str] = []
    removed_fake_action = False
    removed_unavailable_deposit_action = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            kept.append(line)
            continue
        claims_ui_action = bool(
            not has_swap_card
            and _UI_SURFACE_MARKER.search(stripped)
            and _UI_ACTION_MARKER.search(stripped)
            and not _UI_NEGATION_MARKER.search(stripped)
        )
        claims_immediate_signing = bool(
            not has_swap_card
            and re.search(
                r"(?:请|再|然后|确认无误后|到账.*后).{0,20}签名(?:上链)?",
                stripped,
                re.I,
            )
            and not _UI_NEGATION_MARKER.search(stripped)
        )
        claims_unavailable_deposit_action = bool(
            not allow_deposit_guidance
            and _DEPOSIT_UI_MARKER.search(stripped)
            and not _UI_NEGATION_MARKER.search(stripped)
        )
        if claims_ui_action or claims_immediate_signing:
            removed_fake_action = True
            continue
        if claims_unavailable_deposit_action:
            removed_unavailable_deposit_action = True
            continue
        kept.append(line)

    cleaned = "\n".join(kept).strip()
    if removed_fake_action:
        # 删除同一操作列表里的伪步骤后，避免留下从“2.”开始的残缺编号。
        cleaned = re.sub(
            r"(?m)^\s*\d+[.、)）]\s*((?:网络费|平台费|费用)[^\n]*)$",
            r"- \1",
            cleaned,
        )
        guidance = (
            (
                "如果你决定交易，请另发一条包含金额、输入资产和输出资产的完整兑换指令；"
                "系统生成交易卡后再核对真实报价。"
            )
            if allow_trade_guidance
            else "本轮只提供查询与说明，没有生成交易卡或发送签名请求。"
        )
        if guidance not in cleaned:
            cleaned = f"{cleaned}\n\n{guidance}" if cleaned else guidance
    if removed_unavailable_deposit_action:
        # 若充值项是唯一的建议，避免向用户留下一个空的“下一步”标题。
        cleaned = re.sub(
            r"(?i)\n*\s*(?:\*\*)?下一步你可以[：:]?(?:\*\*)?\s*\Z",
            "",
            cleaned,
        ).strip()
    return cleaned


def user_context_allows_deposit_guidance(
    user_message: str,
    *,
    native_fee_shortfall: bool = False,
) -> bool:
    """只有用户明确谈到充值或 Gas/SOL 不足时，才展示充值类后续动作。"""

    return native_fee_shortfall or bool(
        _GAS_OR_DEPOSIT_CONTEXT.search(str(user_message or ""))
    )


def strip_inline_action_section(reply: str) -> str:
    """Remove model-authored action menus; structured quick_actions own the UI."""
    lines = str(reply or "").replace("\r\n", "\n").split("\n")
    for index in range(len(lines) - 1, -1, -1):
        match = _INLINE_ACTION_HEADING.fullmatch(lines[index])
        if not match:
            continue
        cursor = index + 1
        saw_action_content = bool(match.group("rest").strip())
        while cursor < len(lines):
            line = lines[cursor]
            if not line.strip():
                cursor += 1
                continue
            if not _INLINE_ACTION_LIST_ITEM.match(line):
                break
            saw_action_content = True
            cursor += 1
        # An isolated action heading at the end is also UI noise. If ordinary prose
        # follows immediately, leave it untouched to avoid deleting a real section.
        if not saw_action_content and cursor < len(lines):
            continue
        cleaned = [*lines[:index], *lines[cursor:]]
        return "\n".join(cleaned).strip()
    return str(reply or "").strip()


__all__ = [
    "_UI_SURFACE_MARKER",
    "_UI_ACTION_MARKER",
    "_UI_NEGATION_MARKER",
    "_CHAT_QUOTE_ASSURANCE",
    "_DEPOSIT_UI_MARKER",
    "_GAS_OR_DEPOSIT_CONTEXT",
    "_UNVERIFIED_FEE_RESERVE_LINE",
    "_INLINE_ACTION_HEADING",
    "_INLINE_ACTION_LIST_ITEM",
    "_sanitize_unverified_fee_reserve_claims",
    "enforce_reply_ui_contract",
    "user_context_allows_deposit_guidance",
    "strip_inline_action_section",
]
