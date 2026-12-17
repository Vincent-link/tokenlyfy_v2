"""Noa concepts responsibilities."""

from __future__ import annotations
import json
import logging
import re
from typing import Any, List
import hello_agents.trading.fact_registry as trading_fact_registry_module

logger = logging.getLogger(__name__)


def _find_valid_protocol_facts(message: str) -> tuple[Any, list[Any]]:
    registry = trading_fact_registry_module.load_fact_registry()
    relevant = trading_fact_registry_module.find_relevant_facts(message, limit=4)
    fresh = [
        fact for fact in relevant if registry.validate_reference(fact.id).valid
    ]
    if fresh:
        return registry, fresh
    stale = [
        fact
        for fact in relevant
        if registry.validate_reference(fact.id).status == "stale"
    ]
    if stale:
        logger.warning(
            "concept_facts_overdue ids=%s",
            ",".join(fact.id for fact in stale),
        )
    return registry, stale


def has_verified_concept_facts(message: str) -> bool:
    """Return True when the reviewed fact registry covers the protocol query."""

    _registry, facts = _find_valid_protocol_facts(message)
    return bool(facts)


def _build_verified_concept_reply(message: str) -> tuple[str, list[str]]:
    """Render a closed-book protocol answer from the reviewed fact registry."""

    registry, facts = _find_valid_protocol_facts(message)
    if not facts:
        return (
            "这个机制问题尚未被当前已核验的事实库覆盖。为避免凭模型记忆补全，"
            "我暂不提供未经核验的百分比、确认时间或费用结论。你可以补充具体协议字段，"
            "或以 Solana / Jupiter 官方文档为准。",
            [],
        )

    fact_ids = {fact.id for fact in facts}
    lines: list[str] = []
    if "solana.confirmation.levels" in fact_ids and re.search(
        r"act\s+now|wait|继续|执行|现在|等待|再等|确认", message, re.I
    ):
        lines.extend(
            [
                "**结论**：在无法核验这笔交易当前确认级别与 `status.err` 的情况下，"
                "先等待并查询状态更稳妥；达到你业务所需的确认级别且 `status.err` 为 null 后再继续。",
                "",
            ]
        )
    lines.append(f"以下依据 Noa 已核验的协议事实库（{registry.content_version}）：")
    for fact in facts:
        validation = registry.validate_reference(fact.id)
        notes: list[str] = []
        if fact.source.lifecycle != "current":
            notes.append(f"仅适用于 {fact.source.product_version}，{fact.source.lifecycle}")
        if validation.status == "stale":
            notes.append(
                f"待复核：原定复核截止日 {fact.source.review_due_at.isoformat()}"
            )
        lifecycle = f"（{'；'.join(notes)}）" if notes else ""
        lines.extend(
            [
                "",
                f"**{_CONCEPT_TOPIC_LABELS.get(fact.topic, fact.topic)}**{lifecycle}",
                fact.statement_zh,
            ]
        )
        for qualifier in fact.qualifiers_zh:
            lines.append(f"- {qualifier}")
        lines.append(f"来源：{trading_fact_registry_module.markdown_citation(fact)}")
    lines.extend(
        [
            "",
            "以上是协议机制说明，不代表某个具体钱包、代币、报价或交易当前状态；"
            "核对具体对象时仍需提供相应地址、mint、报价或交易签名。",
        ]
    )
    return "\n".join(lines), [fact.id for fact in facts]


def _trading_system_prompt_extras(profile: Any) -> str:
    """拼接注入交易助手 system 的补充段：余额摘要 + 供 get_balance 使用的 connections JSON。"""
    chunks: List[str] = []
    preference_lines: List[str] = []
    if getattr(profile, "coins", None):
        preference_lines.append("关注资产：" + ", ".join(profile.coins[:10]))
    if getattr(profile, "timeframe", ""):
        preference_lines.append("投资周期：" + str(profile.timeframe))
    if getattr(profile, "risk_preference", ""):
        preference_lines.append("风险偏好：" + str(profile.risk_preference))
    if getattr(profile, "notes", ""):
        preference_lines.append("历史备注：" + str(profile.notes)[:500])
    if preference_lines:
        chunks.append(
            "【兼容旧版用户画像】仅用于个性化分析，不代表交易授权：\n"
            + "\n".join(f"- {line}" for line in preference_lines)
        )
    if profile.wallet_summary_only():
        chunks.append(
            "用户已连接钱包余额（仅供参考）：\n" + profile.wallet_summary_only()
        )
    rows = list(profile.wallet_connections or [])
    if rows:
        payload = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            cid = str(r.get("chain_id", "")).strip()
            addr = str(r.get("address", "")).strip()
            if cid and addr:
                payload.append({"chain_id": cid, "address": addr})
        if payload:
            conns_json = json.dumps(payload, ensure_ascii=False)
            chunks.append(
                "【服务端已绑定钱包】若需调用 get_balance 工具查询最新链上余额，请将参数 connections 设为以下 JSON 字符串"
                "（直接复制整段，不要向用户索要地址或 JSON）：\n" + conns_json
            )
    snap = getattr(profile, "wallet_tokens_snapshot", None) or {}
    if isinstance(snap, dict) and snap:
        try:
            snap_json = json.dumps(snap, ensure_ascii=False)
            if len(snap_json) > 8000:
                snap_json = snap_json[:8000] + "…"
            chunks.append(
                "【服务端已知的代币持仓明细（含名称、符号与 logo 元数据；向用户说明持仓时请写名称/符号，不要仅用 mint 地址缩写代替代币名）】\n"
                + snap_json
            )
        except Exception:
            pass
    if rows:
        chunks.append(
            "【界面提示】用户若在网页端已绑定钱包，引导充值时可让用户发送「展示充值二维码」"
            "或点击你提供的充值类快捷建议；收款地址由前端展示服务端登记地址，不要编造地址。"
        )
    return "\n\n".join(chunks) if chunks else ""


_CONCEPT_TOPIC_LABELS = {
    "transaction_confirmation": "交易确认与最终性",
    "transaction_execution": "交易执行与上链",
    "token_permissions": "代币授权与委托权限",
    "transaction_fees": "交易费用",
    "stake_withdrawal": "质押解除与提取",
    "jupiter_quote": "Jupiter 报价语义",
    "jupiter_fees": "Jupiter 与集成方费用",
}
