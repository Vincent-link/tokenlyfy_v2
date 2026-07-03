"""交易预览与签名提醒工具（生成结构化交易卡片，不执行链上交易）"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from hello_agents.tools.base import Tool, ToolParameter

from ..config import get_confirm_before_tx
from ..solana_mints import resolve_mint, token_decimals

TX_CARD_MARKER = "__TX_CARD__"


class PreviewTxTool(Tool):
    """生成链上交易预览；兑换场景会附带前端可点击的交易卡片数据"""

    def __init__(self, name: str = "preview_tx", description: str = ""):
        desc = description or (
            "生成一笔链上交易的预览。兑换(swap)时请填写 input_symbol、output_symbol、input_amount，"
            "前端会展示可点击的交易卡片供用户在 Phantom 中确认。不执行真实交易。"
        )
        super().__init__(name=name, description=desc, expandable=False)

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(name="chain_id", type="string", description="链 ID，如 solana", required=True),
            ToolParameter(name="summary", type="string", description="交易摘要", required=True),
            ToolParameter(
                name="action",
                type="string",
                description="swap（代币兑换）或 transfer（转账），默认 swap",
                required=False,
            ),
            ToolParameter(name="input_symbol", type="string", description="卖出代币符号，如 JUP", required=False),
            ToolParameter(name="output_symbol", type="string", description="买入代币符号，如 USDC", required=False),
            ToolParameter(name="input_amount", type="string", description="卖出数量（人类可读），如 5.26", required=False),
            ToolParameter(name="input_mint", type="string", description="可选，卖出 mint", required=False),
            ToolParameter(name="output_mint", type="string", description="可选，买入 mint", required=False),
            ToolParameter(name="from_address", type="string", description="发起方地址", required=False),
            ToolParameter(name="to_address", type="string", description="接收方或合约地址", required=False),
            ToolParameter(name="value_or_data", type="string", description="金额或补充说明", required=False),
        ]

    def _build_tx_card(self, parameters: Dict[str, Any]) -> Dict[str, Any] | None:
        action = str(parameters.get("action") or "swap").strip().lower()
        if action != "swap":
            return None
        inp_sym = str(parameters.get("input_symbol") or "").strip().upper()
        out_sym = str(parameters.get("output_symbol") or "").strip().upper()
        amount = str(parameters.get("input_amount") or "").strip()
        if not inp_sym or not out_sym or not amount:
            return None
        inp_mint = str(parameters.get("input_mint") or "").strip() or resolve_mint(inp_sym)
        out_mint = str(parameters.get("output_mint") or "").strip() or resolve_mint(out_sym)
        if not inp_mint or not out_mint:
            return None
        return {
            "type": "swap",
            "chain_id": str(parameters.get("chain_id") or "solana"),
            "input_symbol": inp_sym,
            "output_symbol": out_sym,
            "input_mint": inp_mint,
            "output_mint": out_mint,
            "input_amount": amount,
            "input_decimals": token_decimals(inp_mint),
            "summary": str(parameters.get("summary") or f"将 {amount} {inp_sym} 兑换为 {out_sym}"),
            "from_address": str(parameters.get("from_address") or "").strip() or None,
        }

    def run(self, parameters: Dict[str, Any]) -> str:
        prefix = ""
        if get_confirm_before_tx():
            prefix = "【风控】请仅在 Phantom 钱包中确认签名，本助手不代签。\n\n"
        chain_id = parameters.get("chain_id", "")
        summary = parameters.get("summary", "")
        from_addr = parameters.get("from_address", "")
        to_addr = parameters.get("to_address", "")
        value_or_data = parameters.get("value_or_data", "")
        inp_sym = str(parameters.get("input_symbol") or "").strip().upper()
        out_sym = str(parameters.get("output_symbol") or "").strip().upper()
        amount = str(parameters.get("input_amount") or "").strip()

        lines = ["✅ **预览已生成**", ""]
        if inp_sym and out_sym and amount:
            lines.append(f"**兑换**：{amount} {inp_sym} → {out_sym}")
            lines.append("")
            lines.append("点击下方 **「确认兑换」** 卡片，在 Phantom 中完成签名即可。")
        else:
            lines.extend([
                f"**摘要**：{summary}",
                "",
                "请在前端钱包中确认金额与地址后再签名。",
            ])
        if from_addr:
            lines.append(f"来自：`{from_addr}`")
        if to_addr:
            lines.append(f"至：`{to_addr}`")
        if value_or_data:
            lines.append(f"说明：{value_or_data}")
        lines.append("")
        lines.append("⚠️ 本助手不代为签名或执行交易；请在卡片或钱包内自行确认。")

        body = prefix + "\n".join(lines)
        card = self._build_tx_card(parameters)
        if card:
            body += f"\n{TX_CARD_MARKER}{json.dumps(card, ensure_ascii=False)}"
        return body


class RequestSignTool(Tool):
    """提醒用户需要在钱包中完成签名"""

    def __init__(self, name: str = "request_sign", description: str = ""):
        desc = description or "提醒用户需要在 Phantom 中完成签名。"
        super().__init__(name=name, description=desc, expandable=False)

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="message",
                type="string",
                description="需要用户签名的操作说明",
                required=True,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        msg = parameters.get("message", "")
        prefix = ""
        if get_confirm_before_tx():
            prefix = "【风控】已启用交易前确认提示。\n"
        return f"{prefix}【请在前端确认】{msg}\n请打开 Phantom 完成签名，本助手不会代为操作。"
