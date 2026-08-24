"""兑换成功后的下一步推荐（规则兜底 + 可选 LLM）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_JSON_ARR = re.compile(r"\[[\s\S]*\]")


def _reply_with_inline_actions(reply: str, suggestions: List[Dict[str, Any]]) -> str:
    """把原 chips 转为回答内可点击行动列表所需的统一 Markdown。"""
    rows: List[str] = []
    for item in suggestions[:4]:
        kind = str(item.get("kind") or "message")
        label = str(item.get("label") or "").replace("✨", "").strip()
        if kind == "deposit":
            command = "展示充值二维码"
        else:
            command = str(item.get("message") or label).strip()
        if command:
            rows.append(f"- 说「{command}」 → {label or '继续操作'}")
    if not rows:
        return reply
    return f"{reply.rstrip()}\n\n**下一步你可以：**\n" + "\n".join(rows)


def rule_based_post_swap_suggestions(
    *,
    amount: str,
    input_symbol: str,
    output_symbol: str,
    output_amount: str = "",
) -> List[Dict[str, Any]]:
    """HeyElsa 风格默认 chips：组合 / 反向兑换 / 继续买入 / 充值。"""
    inp = (input_symbol or "SOL").upper()
    out = (output_symbol or "USDC").upper()
    amt = (amount or "").strip() or "0.1"

    # 反向兑换：用一小部分输出换回输入（金额启发式）
    reverse_amt = "10" if out in ("USDC", "USDT") else "0.05"
    if output_amount:
        try:
            v = float(str(output_amount).replace(",", ""))
            if out in ("USDC", "USDT") and v > 0:
                reverse_amt = f"{max(v * 0.5, 1):.4g}"
            elif v > 0:
                reverse_amt = f"{max(v * 0.5, 0.01):.6g}"
        except ValueError:
            pass

    more_in = amt
    try:
        more_in = f"{max(float(amt) * 0.5, 0.01 if inp == 'SOL' else 1):.6g}"
    except ValueError:
        pass

    return [
        {
            "id": "portfolio",
            "label": "✨ 查看投资组合",
            "kind": "message",
            "message": "查看投资组合",
        },
        {
            "id": "swap_back",
            "label": f"✨ 换回 {inp}",
            "kind": "message",
            "message": f"用 {reverse_amt} {out} 换 {inp}",
        },
        {
            "id": "buy_more",
            "label": f"✨ 再买一点 {out}",
            "kind": "message",
            "message": f"用 {more_in} {inp} 换 {out}",
        },
        {
            "id": "deposit_qr",
            "label": "✨ 展示充值二维码",
            "kind": "deposit",
        },
    ]


def _normalize_suggestions(raw: Any) -> List[Dict[str, Any]]:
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
        kind = str(item.get("kind") or "message").strip().lower()
        if kind not in ("navigate", "message", "deposit"):
            kind = "message"
        sid = str(item.get("id") or f"suggest_{i}").strip() or f"suggest_{i}"
        row: Dict[str, Any] = {"id": sid, "label": label, "kind": kind}
        if kind == "navigate":
            target = str(item.get("target") or "portfolio").strip() or "portfolio"
            if target == "portfolio":
                row["kind"] = "message"
                row["message"] = "查看投资组合"
            else:
                row["target"] = target
        elif kind == "message":
            msg = str(item.get("message") or "").strip()
            if not msg:
                continue
            row["message"] = msg
        out.append(row)
    return out


def generate_post_swap_suggestions(
    *,
    amount: str,
    input_symbol: str,
    output_symbol: str,
    output_amount: str = "",
    use_llm: bool = True,
) -> Dict[str, Any]:
    """
    返回 { reply, suggestions }。
    reply：成功文案及回答内行动列表；suggestions：兼容旧客户端的结构化动作。
    """
    inp = (input_symbol or "SOL").upper()
    out = (output_symbol or "USDC").upper()
    amt = (amount or "").strip() or "?"
    out_amt = (output_amount or "").strip()
    got = f"约 {out_amt} {out}" if out_amt else out

    reply = f"交易已成功提交并完成：您已将 {amt} {inp} 换成 {got}。"
    fallback = rule_based_post_swap_suggestions(
        amount=amt, input_symbol=inp, output_symbol=out, output_amount=out_amt
    )

    if not use_llm:
        return {
            "reply": _reply_with_inline_actions(reply, fallback),
            "suggestions": fallback,
            "source": "rules",
        }

    prompt = f"""用户刚在 Solana 上完成一笔兑换：
- 支付：{amt} {inp}
- 获得：{got}

请站在链上交易助手角度，给出 3～4 个「下一步」推荐。只输出 JSON 数组，不要其它文字。每项字段：
- id: 短英文 id
- label: 中文，以「✨ 」开头（如「✨ 查看投资组合」）
- kind: message | deposit
- message: kind=message 时，用户点击后直接发送的中文消息（须是可执行意图，如「用 0.05 SOL 换 USDC」）

优先覆盖：看资产、反向兑换、继续同方向小额兑换、充值。“查看投资组合”必须使用
kind=message 且 message="查看投资组合"，让结果返回当前会话。不要推荐跨链/合约/CEX。"""

    try:
        from hello_agents.core.llm import HelloAgentsLLM

        llm = HelloAgentsLLM()
        raw_text = llm.invoke(
            [
                {"role": "system", "content": "你只输出合法 JSON 数组，不要 markdown 代码块。"},
                {"role": "user", "content": prompt},
            ]
        )
        text = (raw_text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        m = _JSON_ARR.search(text)
        parsed = json.loads(m.group(0) if m else text)
        suggestions = _normalize_suggestions(parsed)
        if len(suggestions) >= 2:
            return {
                "reply": _reply_with_inline_actions(reply, suggestions),
                "suggestions": suggestions,
                "source": "llm",
            }
    except Exception as e:
        logger.warning("post-swap LLM suggestions failed: %s", e)

    return {
        "reply": _reply_with_inline_actions(reply, fallback),
        "suggestions": fallback,
        "source": "rules",
    }
