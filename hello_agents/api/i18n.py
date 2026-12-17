"""Request-scoped bilingual (zh/en) localization catalog for Noa API."""

from __future__ import annotations

from contextvars import ContextVar, Token
import math
import re
from typing import Any, Optional

DEFAULT_LOCALE = "zh"
SUPPORTED_LOCALES = frozenset({"zh", "en"})

_locale_var: ContextVar[str] = ContextVar("noa_locale", default=DEFAULT_LOCALE)
_ACCEPT_LANG_PART_RE = re.compile(r"^\s*([A-Za-z0-9*-]+)(?:\s*;(.*))?$")


def normalize_locale(raw: Optional[str]) -> str:
    """Normalize a locale string to 'en' or 'zh' (default 'zh')."""
    return "en" if str(raw or "").strip().lower().startswith("en") else "zh"


def parse_accept_language(header: Optional[str]) -> str:
    """Resolve an HTTP Accept-Language header to 'en' or 'zh' (default 'zh')."""
    raw = str(header or "").strip()
    if not raw:
        return DEFAULT_LOCALE

    candidates: list[tuple[float, int, str]] = []
    for index, item in enumerate(raw.split(",")):
        match = _ACCEPT_LANG_PART_RE.match(item)
        if not match:
            continue
        tag = match.group(1).strip().lower()
        if not tag:
            continue
        params = match.group(2) or ""
        q = 1.0
        invalid_q = False
        for param in params.split(";"):
            key, sep, val = param.partition("=")
            if sep and key.strip().lower() == "q":
                try:
                    parsed = float(val.strip())
                except ValueError:
                    invalid_q = True
                    break
                if not math.isfinite(parsed):
                    invalid_q = True
                    break
                q = parsed
                break
        if invalid_q or q <= 0.0:
            continue
        if tag.startswith("en"):
            candidates.append((min(1.0, q), -index, "en"))
        elif tag.startswith("zh"):
            candidates.append((min(1.0, q), -index, "zh"))

    if not candidates:
        return DEFAULT_LOCALE
    candidates.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return candidates[0][2]


def locale_from_request(request: Any, *, explicit: Optional[str] = None) -> str:
    """Determine request locale from explicit query/arg override or Accept-Language."""
    if explicit is not None and str(explicit).strip():
        return normalize_locale(explicit)
    headers = getattr(request, "headers", None)
    accept_language = (
        headers.get("accept-language")
        if headers is not None and hasattr(headers, "get")
        else None
    )
    return parse_accept_language(accept_language)


def get_locale() -> str:
    """Return the active locale bound to the current execution context."""
    return _locale_var.get()


def bind_locale(raw: Optional[str] = None) -> tuple[str, Token[str]]:
    """Bind a normalized locale into ContextVar and return (locale, reset_token)."""
    locale = normalize_locale(raw)
    return locale, _locale_var.set(locale)


def reset_locale(token: Token[str]) -> None:
    """Restore the previous ContextVar locale binding."""
    _locale_var.reset(token)


_MESSAGES: dict[str, dict[str, str]] = {
    "zh": {
        "error.rate_limited": "请求过于频繁，请稍后重试",
        "error.service_unavailable": "数据服务暂时繁忙，请稍后重试",
        "error.csrf_origin_rejected": "请求来源无法验证，请刷新页面后重试",
        "error.auth_required": "缺少登录凭证，请先使用 Solana 钱包签名登录",
        "error.auth_service_unavailable": "登录服务暂时不可用，请稍后重试",
        "error.auth_invalid": "登录已过期或无效，请重新签名登录",
        "error.user_id_mismatch": "user_id 与登录凭证不一致",
        "error.chat_service_unavailable": "对话服务暂时不可用，请稍后重试",
        "error.chat_timeout": "请求处理超时，请稍后重试",
        "error.wallet_required": "请先连接钱包后再提问",
        "error.session_not_found": "会话不存在",
        "error.session_forbidden": "无权访问该会话",
        "error.turn_lock_unavailable": "会话锁服务暂时不可用，请稍后重试",
        "error.chat_turn_in_progress": "该会话已有请求正在处理，请等待完成后再试",
        "error.invalid_content_length": "请求长度信息无效",
        "error.chat_body_too_large": "请求内容过长，最大允许 {max_bytes} 字节",
        "error.invalid_json_unreadable": "请求正文无法读取",
        "error.invalid_json": "请求正文必须是有效 JSON",
        "error.invalid_json_object": "请求正文必须是 JSON 对象",
        "error.message_required": "缺少 message",
        "error.chat_message_too_long": "消息过长，最大允许 {max_bytes} 字节",
        "error.field_must_be_string": "{field} 必须是字符串",
        "error.field_too_long": "{field} 过长",
        "error.solana_wallet_only": "当前仅支持 Solana 钱包连接",
        "tool.get_balance": "钱包余额工具",
        "tool.discover_solana_assets": "资产发现工具",
        "tool.inspect_solana_token_risk": "技术检查工具",
        "tool.compare_solana_tokens": "资产对比工具",
        "tool.preview_tx": "交易预览工具",
        "tool.unknown": "受限工具",
        "tool.chain_data": "链上数据工具",
        "tool_status.success": "查询完成",
        "tool_status.error": "查询失败",
        "tool_status.timeout": "查询超时",
        "tool_status.cancelled": "已取消",
        "tool_status.denied": "未获准执行",
        "tool_status.unconfirmed": "结果尚未确认",
        "tool_progress.get_balance": "钱包余额工具 · 查询最新余额",
        "tool_progress.discover_solana_assets": "资产发现工具 · 获取 Solana 候选资产",
        "tool_progress.inspect_solana_token_risk": "技术检查工具 · 核验代币权限与流动性",
        "tool_progress.compare_solana_tokens": "资产对比工具 · 比较候选资产",
        "tool_progress.preview_tx": "交易预览工具 · 计算报价与费用",
        "tool_progress.default": "链上数据工具 · 读取所需数据",
        "status.tool_timeout_fallback": "{prefix} · 实时查询超时，改用已同步数据继续",
        "status.tool_unavailable_fallback": "{prefix} · 暂时不可用，继续生成可验证说明",
        "status.semantic_parse": "Flash 语义解析 · 识别意图与操作参数",
        "status.session_context": "会话上下文 · 同步钱包与历史消息",
        "status.asset_info_mint": "资产信息 · 按 mint 核对兑换币种",
        "status.wallet_balance_verify": "钱包余额 · 核实本次可用数量与代币精度",
        "status.intent_resolved": "意图识别 · 已确定所需链上数据",
        "status.generating_answer": "回答生成 · 正在组织查询结果",
        "status.verifying_result": "结果校验 · 核对数据前提与可执行的下一步",
        "status.follow_up_suggestions": "后续建议 · 根据本轮结果选择下一步",
        "status.heartbeat": "仍在查询链上数据并生成回答，请稍候",
        "status.memory_updating": "正在安全更新你的长期记忆",
        "status.intent_product_safety": "意图识别 · 产品能力与安全边界",
        "status.intent_protocol_safety": "意图识别 · 协议机制与安全边界",
        "status.intent_protocol_concept": "意图识别 · 协议机制说明",
        "status.safety_non_custodial": "安全校验 · 核对非托管能力边界与说明",
        "status.safety_assumptions": "安全校验 · 区分用户假设、已知机制与实时状态",
        "status.fact_registry": "官方事实库 · 核对适用范围与来源",
        "status.portfolio_card": "持仓概览 · 准备钱包资产卡片",
        "status.price_alert_card": "价格提醒工具 · 准备确认卡片",
        "status.price_alert_options": "价格提醒工具 · 读取当前价格并准备选项",
        "status.swap_clarify": "交易信息 · 补充兑换参数",
        "status.swap_draft": "交易草稿 · 准备可核对的交易卡片",
        "chat.memory_done_fallback": "记忆操作已完成。",
        "chat.portfolio_card_reply": "你的持仓会显示在下方卡片中，可刷新余额或展开查看全部资产。",
        "portfolio.disclaimer": "盈亏基于已同步链上记录；历史不足或外部转入资产的成本显示为未知，不构成税务报告。",
        "activity.source.noa_assisted": "Noa 辅助",
        "activity.source.imported": "外部转入",
        "activity.source.external": "外部操作",
        "memory.err.invalid_namespace": "无效的记忆 namespace",
        "memory.err.invalid_type": "无效的记忆类型",
        "memory.err.empty_content": "记忆内容不能为空",
        "memory.err.sensitive": "出于安全原因，不能保存助记词、私钥等敏感内容",
        "memory.err.sensitive_short": "不能保存敏感钱包信息",
        "memory.err.scores_numeric": "记忆置信度和重要性必须是数字",
        "memory.err.missing_candidates": "缺少记忆候选内容",
        "memory.err.invalid_source_message_id": "source_message_id 无效",
        "memory.err.session_forbidden": "无权关联该会话",
        "memory.err.source_message_not_found": "来源消息不存在",
        "memory.err.missing_forget_scope": "缺少删除范围",
        "memory.err.missing_source_ref": "缺少来源会话或消息",
        "memory.err.importance_numeric": "importance 必须是数字",
        "memory.err.importance_range": "importance 必须在 0 到 1 之间",
        "memory.err.not_found": "记忆不存在",
        "memory.title.listed": "我的记忆",
        "memory.title.cleared": "已清除长期记忆",
        "memory.title.forgotten": "已忘记",
        "memory.title.undone": "已撤销这次记忆",
        "memory.title.rejected_sensitive": "未保存敏感内容",
        "memory.title.rejected": "未保存",
        "memory.title.dismissed": "仅本次使用，未保存长期记忆",
        "memory.title.stored": "已记住",
        "memory.title.proposed": "是否保存为长期偏好？",
        "memory.reply.listed_header": "我目前记住了：\n\n",
        "memory.reply.empty": "我目前还没有保存你的长期偏好、约束或观点。",
        "memory.reply.cleared": "已清除 {count} 条长期记忆。历史聊天和链上交易记录不会因此删除。",
        "memory.reply.forgotten": "已删除与“{query}”相关的 {count} 条长期记忆。",
        "memory.reply.rejected_sensitive": "出于安全原因，我不会保存助记词、私钥或其他钱包恢复信息。",
        "memory.reply.rejected_empty": "这条内容没有可安全保存的偏好或事项，请换一种更明确的表达。",
        "memory.reply.stored_header": "已记住：\n\n",
        "memory.risk.conservative": "保守",
        "memory.risk.neutral": "中性",
        "memory.risk.aggressive": "激进",
        "memory.timeframe.short": "短线",
        "memory.timeframe.medium": "中线",
        "memory.timeframe.long": "长线",
        "memory.content.risk_preference": "风险偏好：{value}",
        "memory.content.investment_timeframe": "投资周期偏好：{value}",
        "memory.content.max_trade_amount": "单笔交易不超过 {amount} {currency}",
        "memory.content.minimum_liquidity_usd": "只考虑流动性不低于 ${value} 的资产",
        "memory.content.minimum_listing_age_days": "排除上线不足 {days} 天的资产",
        "memory.content.excluded_asset": "不交易 {symbol}",
        "memory.content.watchlist": "关注资产：{symbol}",
    },
    "en": {
        "error.rate_limited": "Too many requests. Please try again later.",
        "error.service_unavailable": "Data service is temporarily busy. Please try again later.",
        "error.csrf_origin_rejected": "Request origin could not be verified. Please refresh the page and try again.",
        "error.auth_required": "Authentication required. Please sign in with your Solana wallet.",
        "error.auth_service_unavailable": "Authentication service is temporarily unavailable. Please try again later.",
        "error.auth_invalid": "Session expired or invalid. Please sign in again.",
        "error.user_id_mismatch": "user_id does not match the authenticated session.",
        "error.chat_service_unavailable": "Chat service is temporarily unavailable. Please try again later.",
        "error.chat_timeout": "Request timed out. Please try again.",
        "error.wallet_required": "Please connect your wallet before asking.",
        "error.session_not_found": "Session not found.",
        "error.session_forbidden": "You do not have access to this session.",
        "error.turn_lock_unavailable": "Session lock service is temporarily unavailable. Please try again later.",
        "error.chat_turn_in_progress": "A request is already in progress for this session. Please wait until it finishes.",
        "error.invalid_content_length": "Invalid Content-Length header.",
        "error.chat_body_too_large": "Request body is too large (maximum {max_bytes} bytes).",
        "error.invalid_json_unreadable": "Request body could not be read.",
        "error.invalid_json": "Request body must be valid JSON.",
        "error.invalid_json_object": "Request body must be a JSON object.",
        "error.message_required": "Missing message.",
        "error.chat_message_too_long": "Message is too long (maximum {max_bytes} bytes).",
        "error.field_must_be_string": "{field} must be a string.",
        "error.field_too_long": "{field} is too long.",
        "error.solana_wallet_only": "Only Solana wallet connections are currently supported.",
        "tool.get_balance": "Wallet Balance Tool",
        "tool.discover_solana_assets": "Asset Discovery Tool",
        "tool.inspect_solana_token_risk": "Token Risk Tool",
        "tool.compare_solana_tokens": "Token Compare Tool",
        "tool.preview_tx": "Trade Preview Tool",
        "tool.unknown": "Restricted Tool",
        "tool.chain_data": "On-Chain Data Tool",
        "tool_status.success": "Completed",
        "tool_status.error": "Failed",
        "tool_status.timeout": "Timed out",
        "tool_status.cancelled": "Cancelled",
        "tool_status.denied": "Denied",
        "tool_status.unconfirmed": "Unconfirmed",
        "tool_progress.get_balance": "Wallet Balance Tool · Fetching latest balance",
        "tool_progress.discover_solana_assets": "Asset Discovery Tool · Finding Solana candidates",
        "tool_progress.inspect_solana_token_risk": "Token Risk Tool · Checking authorities & liquidity",
        "tool_progress.compare_solana_tokens": "Token Compare Tool · Comparing candidates",
        "tool_progress.preview_tx": "Trade Preview Tool · Estimating quote & fees",
        "tool_progress.default": "On-Chain Data Tool · Reading required data",
        "status.tool_timeout_fallback": "{prefix} · Live query timed out; continuing with synced data",
        "status.tool_unavailable_fallback": "{prefix} · Temporarily unavailable; continuing with verifiable details",
        "status.semantic_parse": "Semantic Parsing · Identifying intent & parameters",
        "status.session_context": "Session Context · Syncing wallet & history",
        "status.asset_info_mint": "Asset Info · Verifying token mints",
        "status.wallet_balance_verify": "Wallet Balance · Checking available amount & decimals",
        "status.intent_resolved": "Intent Recognition · Required on-chain data identified",
        "status.generating_answer": "Answer Generation · Organizing results",
        "status.verifying_result": "Result Verification · Checking assumptions & next steps",
        "status.follow_up_suggestions": "Follow-up Suggestions · Preparing next steps",
        "status.heartbeat": "Still fetching on-chain data and generating the response, please wait",
        "status.memory_updating": "Safely updating your long-term memory",
        "status.intent_product_safety": "Intent Recognition · Product capabilities & safety boundaries",
        "status.intent_protocol_safety": "Intent Recognition · Protocol mechanics & safety boundaries",
        "status.intent_protocol_concept": "Intent Recognition · Protocol mechanics overview",
        "status.safety_non_custodial": "Safety Check · Verifying non-custodial boundaries",
        "status.safety_assumptions": "Safety Check · Separating assumptions from live state",
        "status.fact_registry": "Fact Registry · Verifying scope & sources",
        "status.portfolio_card": "Portfolio Overview · Preparing wallet asset card",
        "status.price_alert_card": "Price Alert Tool · Preparing confirmation card",
        "status.price_alert_options": "Price Alert Tool · Fetching current price & options",
        "status.swap_clarify": "Trade Info · Completing swap parameters",
        "status.swap_draft": "Trade Draft · Preparing reviewable swap card",
        "chat.memory_done_fallback": "Memory update completed.",
        "chat.portfolio_card_reply": "Your holdings are shown in the card below. You can refresh balances or expand to view all assets.",
        "portfolio.disclaimer": "PnL is based on synced on-chain records; assets with incomplete history or external inflows show unknown cost basis. This is not a tax report.",
        "activity.source.noa_assisted": "Noa Assisted",
        "activity.source.imported": "External Inflow",
        "activity.source.external": "External Activity",
        "memory.err.invalid_namespace": "Invalid memory namespace.",
        "memory.err.invalid_type": "Invalid memory type.",
        "memory.err.empty_content": "Memory content cannot be empty.",
        "memory.err.sensitive": "For security reasons, seed phrases, private keys, and similar sensitive content cannot be saved.",
        "memory.err.sensitive_short": "Sensitive wallet information cannot be saved.",
        "memory.err.scores_numeric": "Memory confidence and importance must be numbers.",
        "memory.err.missing_candidates": "Missing memory candidate content.",
        "memory.err.invalid_source_message_id": "Invalid source_message_id.",
        "memory.err.session_forbidden": "You do not have permission to link this session.",
        "memory.err.source_message_not_found": "Source message not found.",
        "memory.err.missing_forget_scope": "Missing deletion scope.",
        "memory.err.missing_source_ref": "Missing source session or message.",
        "memory.err.importance_numeric": "importance must be a number.",
        "memory.err.importance_range": "importance must be between 0 and 1.",
        "memory.err.not_found": "Memory not found.",
        "memory.title.listed": "My Memories",
        "memory.title.cleared": "Long-Term Memories Cleared",
        "memory.title.forgotten": "Forgotten",
        "memory.title.undone": "Memory Undone",
        "memory.title.rejected_sensitive": "Sensitive Content Not Saved",
        "memory.title.rejected": "Not Saved",
        "memory.title.dismissed": "Used for this turn only; not saved",
        "memory.title.stored": "Remembered",
        "memory.title.proposed": "Save as a long-term preference?",
        "memory.reply.listed_header": "Here is what I currently remember:\n\n",
        "memory.reply.empty": "I haven't saved any long-term preferences, constraints, or views for you yet.",
        "memory.reply.cleared": "Cleared {count} long-term memories. Chat history and on-chain transaction records are unaffected.",
        "memory.reply.forgotten": 'Removed {count} long-term memories matching "{query}".',
        "memory.reply.rejected_sensitive": "For security reasons, I won't save seed phrases, private keys, or other wallet recovery information.",
        "memory.reply.rejected_empty": "I couldn't find a preference or note to safely save here. Please phrase it more explicitly.",
        "memory.reply.stored_header": "Remembered:\n\n",
        "memory.risk.conservative": "conservative",
        "memory.risk.neutral": "neutral",
        "memory.risk.aggressive": "aggressive",
        "memory.timeframe.short": "short-term",
        "memory.timeframe.medium": "medium-term",
        "memory.timeframe.long": "long-term",
        "memory.content.risk_preference": "Risk preference: {value}",
        "memory.content.investment_timeframe": "Investment timeframe: {value}",
        "memory.content.max_trade_amount": "Max single trade: {amount} {currency}",
        "memory.content.minimum_liquidity_usd": "Minimum liquidity: ${value}",
        "memory.content.minimum_listing_age_days": "Exclude tokens listed fewer than {days} days",
        "memory.content.excluded_asset": "Do not trade {symbol}",
        "memory.content.watchlist": "Watchlist: {symbol}",
    },
}


def t(key: str, *, locale: Optional[str] = None, **kwargs: Any) -> str:
    """Translate a message catalog key using explicit or ContextVar locale."""
    loc = normalize_locale(locale) if locale is not None else get_locale()
    template = _MESSAGES.get(loc, _MESSAGES[DEFAULT_LOCALE]).get(key)
    if template is None:
        template = _MESSAGES[DEFAULT_LOCALE].get(key, key)
    if kwargs:
        return template.format(**kwargs)
    return template
