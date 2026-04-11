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
        "description": "生成一笔链上交易的预览说明，供用户在前端钱包中确认并签名。不执行真实交易。",
        "parameters": {
            "type": "object",
            "properties": {
                "chain_id": {"type": "string", "description": "链 ID，如 solana 或 eip155:1"},
                "summary": {"type": "string", "description": "交易摘要，例如：向 0x... 转账 0.1 ETH"},
                "from_address": {"type": "string", "description": "发起方地址"},
                "to_address": {"type": "string", "description": "接收方或合约地址"},
                "value_or_data": {"type": "string", "description": "金额（原生）或 data 简要说明"},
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
