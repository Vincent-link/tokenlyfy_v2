"""交易助手工具 OpenAI 格式 schema（get_balance、preview_tx、request_sign）
以及 Phase 1 兑换意图（swap intent）结构化字段。
"""

import re
from typing import List, Dict, Any, Optional

from hello_agents.solana_trading.constants import (
    CORE_MINT_BY_SYMBOL,
    JUP_MINT,
    SOL_MINT,
    USDC_MINT,
    USDT_MINT,
)

MINT_BY_SYMBOL: Dict[str, str] = dict(CORE_MINT_BY_SYMBOL)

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
        "description": "旧版纯说明能力，不会访问或唤起浏览器钱包，也不会发送签名请求。",
        "parameters": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "需要用户签名的操作说明，例如：请确认在 Solana 上向 XXX 转账 10 USDC"},
            },
            "required": ["message"],
        },
    },
}

# Phase 1–2：结构化兑换意图（非 LLM tool；由后端解析后经 /trading/chat 的 ui 字段下发）
SWAP_INTENT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "description": (
        "Solana ExactIn 兑换意图；任意 SPL Token 均可交易，非核心符号必须带完整 mint；"
        "前端据此展示 Review CTA，不直接执行交易。"
    ),
    "properties": {
        "action": {"type": "string", "const": "swap"},
        "input_symbol": {
            "type": "string",
            "description": "输入代币显示符号；非核心资产必须同时提供 input_mint",
        },
        "output_symbol": {
            "type": "string",
            "description": "输出代币显示符号；非核心资产必须同时提供 output_mint",
        },
        "input_mint": {"type": "string", "description": "输入 mint（可选）"},
        "output_mint": {"type": "string", "description": "输出 mint（可选）"},
        "amount": {"type": "string", "description": "人类可读数量，如 0.1"},
        "mode": {"type": "string", "const": "exact_in", "description": "ExactIn：固定输入数量"},
    },
    "required": ["action", "input_symbol", "output_symbol", "amount", "mode"],
}


def build_sol_usdc_swap_intent(amount: str) -> Dict[str, Any]:
    """构造 SOL→USDC ExactIn 意图。"""
    return build_swap_intent("SOL", "USDC", amount)


def build_usdc_sol_swap_intent(amount: str) -> Dict[str, Any]:
    """构造 USDC→SOL ExactIn 意图。"""
    return build_swap_intent("USDC", "SOL", amount)


_SOLANA_MINT = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def build_swap_intent(
    input_symbol: str,
    output_symbol: str,
    amount: str,
    *,
    input_mint: str = "",
    output_mint: str = "",
) -> Dict[str, Any]:
    """构造 Solana ExactIn 兑换意图；显式 mint 优先于常用符号映射。"""
    inp = (input_symbol or "").strip().upper()
    out = (output_symbol or "").strip().upper()
    amt = (amount or "").strip()
    return {
        "action": "swap",
        "input_symbol": inp,
        "output_symbol": out,
        "input_mint": (input_mint or MINT_BY_SYMBOL.get(inp, "")).strip(),
        "output_mint": (output_mint or MINT_BY_SYMBOL.get(out, "")).strip(),
        "amount": amt,
        "mode": "exact_in",
    }


def normalize_swap_intent(raw: Any) -> Optional[Dict[str, Any]]:
    """校验任意 Solana ExactIn 意图；非核心资产必须使用精确 mint。"""
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "").strip().lower()
    if action != "swap":
        return None
    inp = str(raw.get("input_symbol") or "").strip().upper()
    out = str(raw.get("output_symbol") or "").strip().upper()
    amount = str(raw.get("amount") or "").strip()
    mode = str(raw.get("mode") or "exact_in").strip().lower()
    input_mint = str(raw.get("input_mint") or MINT_BY_SYMBOL.get(inp, "")).strip()
    output_mint = str(raw.get("output_mint") or MINT_BY_SYMBOL.get(out, "")).strip()
    # 核心符号只能对应官方 mint，避免同名假币借用 SOL/USDC 等身份。
    if inp in MINT_BY_SYMBOL and input_mint != MINT_BY_SYMBOL[inp]:
        return None
    if out in MINT_BY_SYMBOL and output_mint != MINT_BY_SYMBOL[out]:
        return None
    mint_pair = (
        input_mint != output_mint
        and bool(_SOLANA_MINT.fullmatch(input_mint))
        and bool(_SOLANA_MINT.fullmatch(output_mint))
    )
    if not mint_pair or mode != "exact_in" or not amount:
        return None
    try:
        if float(amount) <= 0:
            return None
    except ValueError:
        return None
    return build_swap_intent(
        inp or "SPL",
        out or "SPL",
        amount,
        input_mint=input_mint,
        output_mint=output_mint,
    )


def get_trading_tool_schemas() -> List[Dict[str, Any]]:
    """返回交易助手全部工具的 OpenAI tools 列表"""
    return [GET_BALANCE_SCHEMA, PREVIEW_TX_SCHEMA, REQUEST_SIGN_SCHEMA]
