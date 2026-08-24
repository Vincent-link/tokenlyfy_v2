"""根据对话上下文，用大模型生成可点击下一步建议（chips）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_JSON_ARR = re.compile(r"\[[\s\S]*\]")

_SYSTEM = (
    "你是 Solana 链上助手的「下一步动作」规划器。"
    "只输出合法 JSON 数组，不要 markdown 代码块，不要解释。"
)


def _normalize(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    for i, item in enumerate(raw[:4]):
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        if not label.startswith("✨"):
            label = f"✨ {label}"
        # 短标题，避免把分析长句塞进 chip
        bare = label.lstrip("✨ ").strip()
        if len(bare) > 18:
            bare = bare[:17] + "…"
            label = f"✨ {bare}"
        kind = str(item.get("kind") or "message").strip().lower()
        if kind not in ("navigate", "message", "deposit"):
            kind = "message"
        sid = str(item.get("id") or f"suggest_{i}").strip() or f"suggest_{i}"
        row: Dict[str, Any] = {"id": sid, "label": label, "kind": kind}
        if kind == "navigate":
            row["target"] = str(item.get("target") or "portfolio").strip() or "portfolio"
        elif kind == "deposit":
            pass
        else:
            msg = str(item.get("message") or "").strip()
            if not msg or len(msg) > 80:
                continue
            # 拒绝把分析原文当意图
            if any(x in msg for x in ("**", "流动性极差", "已归零", "不要授权", "不要尝试")):
                continue
            row["message"] = msg
        out.append(row)
    return out


def generate_contextual_follow_up_actions(
    *,
    user_message: str,
    assistant_reply: str,
    history: Optional[List[Dict[str, str]]] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """
    分析本轮用户问题与助手回答，生成 2～4 条可点击下一步。
    返回 { suggestions, source }；source 为 llm | empty。
    """
    if not use_llm:
        return {"suggestions": [], "source": "empty"}

    user = (user_message or "").strip()[:800]
    reply = (assistant_reply or "").strip()[:2500]
    hist_lines: List[str] = []
    for row in (history or [])[-4:]:
        if not isinstance(row, dict):
            continue
        role = str(row.get("role") or "")
        content = str(row.get("content") or "").strip()[:400]
        if role and content:
            hist_lines.append(f"{role}: {content}")
    hist_block = "\n".join(hist_lines) if hist_lines else "(无)"

    prompt = f"""根据对话，推断用户接下来最可能想做的 2～4 个可执行动作，输出 JSON 数组。

近期上下文：
{hist_block}

本轮用户：
{user or "(空)"}

本轮助手回答：
{reply or "(空)"}

每项字段：
- id: 短英文
- label: 中文短标题，以「✨ 」开头，≤16 字（如「✨ 换 0.05 SOL」「✨ 查看核心资产」）
- kind: message | navigate | deposit
- message: kind=message 时必填，用户点击后直接发送的祈使/请求句（可执行，如「用 0.05 SOL 换 USDC」「请只列出有价值的核心持仓」）
- target: kind=navigate 时用 portfolio

要求：
1. 必须贴合本轮语境，不要千篇一律的固定菜单。
2. 必须是用户能点的下一步动作，禁止摘抄分析原文、定义、警告（如「流动性极差」「不要授权」）。
3. 若助手在问兑换金额，给出具体金额档位（message 写成「用 x SOL 换 USDC」）。
4. 若在谈粉尘/归零币，给「查看核心资产」「换一点 USDC」「查看投资组合」等建设性动作。
5. 支持任意 Solana Token；非核心资产的交易建议必须保留上下文中的完整 mint，两个非核心资产互换时双方都要带 mint。不要凭非核心符号猜测合约。
6. 若语境涉及 Gas、手续费、补充 SOL、SOL 余额偏紧/不够：必须至少包含一条 kind=deposit、label 含「充值 SOL」的建议（打开充值二维码）；可另给「用 USDC/JUP 换 SOL」作为调仓选项。不要只给钱包内兑换。
只输出 JSON 数组。"""

    try:
        from hello_agents.core.llm import HelloAgentsLLM

        llm = HelloAgentsLLM()
        raw_text = llm.invoke(
            [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": prompt},
            ]
        )
        text = (raw_text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        m = _JSON_ARR.search(text)
        parsed = json.loads(m.group(0) if m else text)
        suggestions = _normalize(parsed)
        suggestions = _ensure_deposit_for_gas_context(user, reply, suggestions)
        if len(suggestions) >= 2:
            return {"suggestions": suggestions, "source": "llm"}
        if suggestions:
            return {"suggestions": suggestions, "source": "llm"}
    except Exception as e:
        logger.warning("contextual follow-up LLM failed: %s", e)

    return {"suggestions": [], "source": "empty"}


def _looks_like_gas_or_low_sol(user: str, reply: str) -> bool:
    blob = f"{user}\n{reply}".lower()
    keys = (
        "gas",
        "手续费",
        "补充 sol",
        "补充gas",
        "充值 sol",
        "转入 sol",
        "sol 只有",
        "sol只有",
        "不够",
        "偏紧",
        "留够",
    )
    return any(k in blob for k in keys)


def _ensure_deposit_for_gas_context(
    user: str,
    reply: str,
    suggestions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Gas/SOL 不足场景：若 LLM 漏了充值，补一条 deposit chip（不替换其它语境化建议）。"""
    if not _looks_like_gas_or_low_sol(user, reply):
        return suggestions
    if any(str(s.get("kind") or "") == "deposit" for s in suggestions):
        return suggestions
    deposit = {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"}
    # 放在最前，突出「真正增加 SOL」的路径
    return [deposit, *suggestions][:4]
