"""交易预览与签名提醒工具（仅生成说明，不执行链上交易）"""

from __future__ import annotations

from typing import Any, Dict, List

from hello_agents.tools.base import Tool, ToolParameter

from ..config import get_confirm_before_tx


class PreviewTxTool(Tool):
    """生成链上交易预览说明，引导用户在前端钱包中确认并签名"""

    def __init__(self, name: str = "preview_tx", description: str = ""):
        desc = description or "生成一笔链上交易的预览说明，供用户在前端钱包中确认并签名。不执行真实交易。"
        super().__init__(name=name, description=desc, expandable=False)

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(name="chain_id", type="string", description="链 ID，如 solana 或 eip155:1", required=True),
            ToolParameter(name="summary", type="string", description="交易摘要，例如：向 0x... 转账 0.1 ETH", required=True),
            ToolParameter(name="from_address", type="string", description="发起方地址", required=False),
            ToolParameter(name="to_address", type="string", description="接收方或合约地址", required=False),
            ToolParameter(name="value_or_data", type="string", description="金额（原生）或 data 简要说明", required=False),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        prefix = ""
        if get_confirm_before_tx():
            prefix = "【风控】已启用交易前确认提示；请仅在自己的钱包中签名，本助手不代签。\n\n"
        chain_id = parameters.get("chain_id", "")
        summary = parameters.get("summary", "")
        from_addr = parameters.get("from_address", "")
        to_addr = parameters.get("to_address", "")
        value_or_data = parameters.get("value_or_data", "")
        lines = [
            "【交易预览】请在前端钱包中确认后再签名。",
            f"链：{chain_id}",
            f"摘要：{summary}",
        ]
        if from_addr:
            lines.append(f"来自：{from_addr}")
        if to_addr:
            lines.append(f"至：{to_addr}")
        if value_or_data:
            lines.append(f"金额/说明：{value_or_data}")
        lines.append("—— 请打开钱包确认并完成签名，本助手不代为执行交易。")
        return prefix + "\n".join(lines)


class RequestSignTool(Tool):
    """旧版纯文案工具；不会访问浏览器钱包，不应注册到正式交易 Agent。"""

    def __init__(self, name: str = "request_sign", description: str = ""):
        desc = description or (
            "仅生成钱包签名说明，不会向钱包发送请求；正式交易流程不应调用此工具。"
        )
        super().__init__(name=name, description=desc, expandable=False)

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="message",
                type="string",
                description="需要用户签名的操作说明，例如：请确认在 Solana 上向 XXX 转账 10 USDC",
                required=True,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        msg = parameters.get("message", "")
        prefix = ""
        if get_confirm_before_tx():
            prefix = "【风控】已启用交易前确认提示。\n"
        return (
            f"{prefix}【尚未发起钱包请求】{msg}\n"
            "请在前端结构化交易卡片中核对后点击「确认交易」；"
            "只有该按钮会调用当前钱包，本工具不会发送签名请求。"
        )
