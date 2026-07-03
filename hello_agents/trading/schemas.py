"""交易助手工具 OpenAI 格式 schema（get_balance、preview_tx、request_sign）"""

from typing import List, Dict, Any

# 与 ToolRegistry.get_tool_schemas_openai() 生成的格式一致，供直接使用或与自定义工具一起传给 LLM

GET_BALANCE_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "get_balance",
        "description": "查询用户已连接钱包在多条链上的余额汇总。传入 connections 列表，每项包含 chain_id 与 address。",
        "parameters": {
            "type": "object",
            "properties": {
                "connections": {
                    "type": "array",
                    "description": "连接列表，每项为 { chain_id: 链标识如 solana/eip155:1, address: 钱包地址 }",
                    "items": {
                        "type": "object",
                        "properties": {
                            "chain_id": {"type": "string", "description": "链 ID，如 solana, eip155:1, eip155:56, eip155:137"},
                            "address": {"type": "string", "description": "钱包地址"},
                        },
                        "required": ["chain_id", "address"],
                    },
                },
            },
            "required": ["connections"],
        },
    },
}

PREVIEW_TX_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "preview_tx",
        "description": "生成交易预览；兑换时必须填 input_symbol、output_symbol、input_amount，前端展示可点击交易卡片。",
        "parameters": {
            "type": "object",
            "properties": {
                "chain_id": {"type": "string", "description": "链 ID，如 solana"},
                "summary": {"type": "string", "description": "交易摘要"},
                "action": {"type": "string", "description": "swap 或 transfer，默认 swap"},
                "input_symbol": {"type": "string", "description": "卖出代币，如 JUP"},
                "output_symbol": {"type": "string", "description": "买入代币，如 USDC"},
                "input_amount": {"type": "string", "description": "卖出数量，人类可读"},
                "input_mint": {"type": "string", "description": "可选 mint"},
                "output_mint": {"type": "string", "description": "可选 mint"},
                "from_address": {"type": "string", "description": "发起方地址"},
                "to_address": {"type": "string", "description": "接收方地址"},
                "value_or_data": {"type": "string", "description": "补充说明"},
            },
            "required": ["chain_id", "summary"],
        },
    },
}

REQUEST_SIGN_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "request_sign",
        "description": "提醒用户需要在钱包中完成签名。返回一段说明文案，引导用户在前端确认并签名。",
        "parameters": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "需要用户签名的操作说明，例如：请确认在 Solana 上向 XXX 转账 10 USDC"},
            },
            "required": ["message"],
        },
    },
}


def get_trading_tool_schemas() -> List[Dict[str, Any]]:
    """返回交易助手全部工具的 OpenAI tools 列表"""
    return [GET_BALANCE_SCHEMA, PREVIEW_TX_SCHEMA, REQUEST_SIGN_SCHEMA]
