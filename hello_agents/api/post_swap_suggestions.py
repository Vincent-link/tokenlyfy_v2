"""兑换完成后的确定性下一步推荐。

这里刻意不让大模型自由生成可点击交易动作。点击动作会再次进入交易意图解析，
因此数量、币种与 mint 都必须来自刚完成的交易，而不能使用「一点」或模型猜测值。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, localcontext
import re
from typing import Any, Dict, List, Optional

from hello_agents.solana_trading.constants import CORE_MINT_BY_SYMBOL


_SOLANA_MINT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,19}$")


def _positive_amount(value: Any) -> Optional[Decimal]:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    return amount


def _format_amount(value: Decimal) -> str:
    """输出普通十进制，不使用科学计数法，也不补虚假的精度。"""
    rendered = format(value, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _normalize_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    return symbol if _SYMBOL.fullmatch(symbol) else ""


def _resolve_mint(symbol: str, supplied: Any) -> str:
    """核心资产只认官方 mint；非核心资产必须由调用方明确传入。"""
    if symbol in CORE_MINT_BY_SYMBOL:
        return CORE_MINT_BY_SYMBOL[symbol]
    mint = str(supplied or "").strip()
    return mint if _SOLANA_MINT.fullmatch(mint) else ""


def _asset_text(symbol: str, mint: str) -> str:
    return f"{symbol}（{mint}）" if mint else symbol


def _swap_message(
    amount: str,
    input_symbol: str,
    input_mint: str,
    output_symbol: str,
    output_mint: str,
) -> str:
    """生成可被交易意图解析器重新识别、同时完整标注 mint 的指令。"""
    input_asset = (
        input_symbol
        if input_symbol in CORE_MINT_BY_SYMBOL
        else f"{input_symbol} mint：{input_mint}"
    )
    output_asset = (
        output_symbol
        if output_symbol in CORE_MINT_BY_SYMBOL
        else f"{output_symbol} mint：{output_mint}"
    )
    message = f"用 {amount} {input_asset} 换 {output_asset}"
    core_mints: List[str] = []
    if input_symbol in CORE_MINT_BY_SYMBOL:
        core_mints.append(f"{input_symbol} mint：{input_mint}")
    if output_symbol in CORE_MINT_BY_SYMBOL:
        core_mints.append(f"{output_symbol} mint：{output_mint}")
    if core_mints:
        message += "（" + "；".join(core_mints) + "）"
    return message


def _reply_with_inline_actions(reply: str, suggestions: List[Dict[str, Any]]) -> str:
    """兼容旧客户端：把结构化动作同步写进正文。"""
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


def _message_action(
    *,
    action_id: str,
    label: str,
    message: str,
    description: str = "",
    amount: str = "",
    input_symbol: str = "",
    input_mint: str = "",
    output_symbol: str = "",
    output_mint: str = "",
) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "id": action_id,
        "label": f"✨ {label}",
        "kind": "message",
        "message": message,
    }
    if description:
        row["description"] = description
    # 方便客户端和评测验证动作确实绑定了交易实体。
    if amount:
        row["amount"] = amount
    if input_symbol:
        row["input_symbol"] = input_symbol
    if input_mint:
        row["input_mint"] = input_mint
    if output_symbol:
        row["output_symbol"] = output_symbol
    if output_mint:
        row["output_mint"] = output_mint
    return row


def rule_based_post_swap_suggestions(
    *,
    amount: str,
    input_symbol: str,
    output_symbol: str,
    input_mint: str = "",
    output_mint: str = "",
    output_amount: str = "",
) -> List[Dict[str, Any]]:
    """只根据本次成交事实生成动作，不推测余额或下一笔交易金额。"""
    inp = _normalize_symbol(input_symbol)
    out = _normalize_symbol(output_symbol)
    paid = _positive_amount(amount)
    received = _positive_amount(output_amount)
    inp_mint = _resolve_mint(inp, input_mint)
    out_mint = _resolve_mint(out, output_mint)

    suggestions: List[Dict[str, Any]] = [
        _message_action(
            action_id="portfolio",
            label="查看最新投资组合",
            message="查看投资组合",
            description="核对本次成交后的链上余额",
        )
    ]

    paid_text = _format_amount(paid) if paid is not None else ""
    received_text = _format_amount(received) if received is not None else ""

    # 核对动作也要完整绑定两侧资产；非核心币缺 mint 时宁可不展示。
    if paid_text and inp and out and inp_mint and out_mint:
        if received_text:
            label = f"核对 {received_text} {out} 预计到账"
            message = (
                f"核对本次兑换到账：支付 {paid_text} {_asset_text(inp, inp_mint)}，"
                f"成交前报价预计到账 {received_text} {_asset_text(out, out_mint)}"
            )
            description = f"以链上实际入账为准；支付资产 mint：{inp_mint}；到账资产 mint：{out_mint}"
        else:
            label = f"核对 {paid_text} {inp} → {out} 成交"
            message = (
                f"核对本次兑换成交：支付 {paid_text} {_asset_text(inp, inp_mint)}，"
                f"输出资产为 {_asset_text(out, out_mint)}"
            )
            description = f"查询链上实际到账数量；输入 mint：{inp_mint}；输出 mint：{out_mint}"
        suggestions.append(
            _message_action(
                action_id="verify_receipt",
                label=label,
                message=message,
                description=description,
                amount=paid_text,
                input_symbol=inp,
                input_mint=inp_mint,
                output_symbol=out,
                output_mint=out_mint,
            )
        )

    # 只有已知本次预计输出数量，才能安全给出反向兑换数量；严格使用一半，
    # 因而不会出现旧逻辑中 0.4 USDC 却建议兑换 1 USDC 的情况。
    if received is not None and inp and out and inp_mint and out_mint:
        with localcontext() as ctx:
            ctx.prec = max(50, len(received.as_tuple().digits) + 8)
            reverse = received / Decimal(2)
        reverse_text = _format_amount(reverse)
        suggestions.append(
            _message_action(
                action_id="swap_back_half",
                label=f"用 {reverse_text} {out} 换回 {inp}",
                message=_swap_message(
                    reverse_text,
                    out,
                    out_mint,
                    inp,
                    inp_mint,
                ),
                description=(
                    f"数量为本次预计到账 {received_text} {out} 的 50%；"
                    f"输入 mint：{out_mint}；输出 mint：{inp_mint}"
                ),
                amount=reverse_text,
                input_symbol=out,
                input_mint=out_mint,
                output_symbol=inp,
                output_mint=inp_mint,
            )
        )

    # 保留旧客户端已有的充值入口；它是 UI 操作，不是含糊的交易指令。
    suggestions.append(
        {
            "id": "deposit_qr",
            "label": "✨ 展示 Solana 充值二维码",
            "description": "向当前连接的 Solana 钱包转入资产",
            "kind": "deposit",
        }
    )
    return suggestions[:4]


def generate_post_swap_suggestions(
    *,
    amount: str,
    input_symbol: str,
    output_symbol: str,
    input_mint: str = "",
    output_mint: str = "",
    output_amount: str = "",
    use_llm: bool = True,
) -> Dict[str, Any]:
    """返回 ``{reply, suggestions}``，保持既有 API 形状。

    ``use_llm`` 继续保留以兼容现有调用方，但可点击动作始终使用确定性规则。
    交易动作不能依赖模型补全数量或 mint。
    """
    del use_llm

    inp = _normalize_symbol(input_symbol)
    out = _normalize_symbol(output_symbol)
    paid = _positive_amount(amount)
    received = _positive_amount(output_amount)
    inp_mint = _resolve_mint(inp, input_mint)
    out_mint = _resolve_mint(out, output_mint)

    paid_text = _format_amount(paid) if paid is not None else ""
    received_text = _format_amount(received) if received is not None else ""
    if paid_text and inp and out:
        reply = f"交易已完成：已支付 {paid_text} {inp}，输出资产为 {out}。"
    else:
        reply = "交易已完成，请在投资组合中核对链上实际成交结果。"
    if received_text and out:
        reply += f" 成交前报价预计到账 {received_text} {out}，实际到账以链上记录为准。"

    fallback = rule_based_post_swap_suggestions(
        amount=paid_text,
        input_symbol=inp,
        output_symbol=out,
        input_mint=inp_mint,
        output_mint=out_mint,
        output_amount=received_text,
    )
    return {
        "reply": _reply_with_inline_actions(reply, fallback),
        "suggestions": fallback,
        "source": "rules",
    }
