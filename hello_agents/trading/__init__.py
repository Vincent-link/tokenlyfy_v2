"""链上交易助手：多链余额、交易预览与签名提醒"""

from __future__ import annotations

from .agent import TradingAgent
from .config import (
    build_intent_llm,
    get_enabled_chain_ids,
    get_confirm_before_tx,
    get_fast_model_id,
    get_intent_llm_api_key,
    get_intent_llm_base_url,
    get_intent_llm_model_id,
    get_max_turns,
    get_reasoning_max_turns,
    get_reasoning_model_id,
)
from .intent import IntentResult, classify_trading_intent
from .prompts import TRADING_REASONING_PROMPT_EXTRA, TRADING_SYSTEM_PROMPT
from .schemas import (
    get_trading_tool_schemas,
    GET_BALANCE_SCHEMA,
    PREVIEW_TX_SCHEMA,
    REQUEST_SIGN_SCHEMA,
    SWAP_INTENT_SCHEMA,
    build_sol_usdc_swap_intent,
    build_usdc_sol_swap_intent,
    build_swap_intent,
    normalize_swap_intent,
    SOL_MINT,
    USDC_MINT,
    USDT_MINT,
    JUP_MINT,
    MINT_BY_SYMBOL,
)
from .tools import ChainBalanceTool, PreviewTxTool, RequestSignTool


def build_trading_llm(*, use_reasoning: bool = False):
    """按意图选择快速模型或推理模型。"""
    from hello_agents.core.llm import HelloAgentsLLM

    if use_reasoning:
        model = get_reasoning_model_id()
        # 推理模型温度略低，利于稳妥分析
        return HelloAgentsLLM(model=model, temperature=0.4)
    model = get_fast_model_id()
    return HelloAgentsLLM(model=model, temperature=0.7)


def create_trading_assistant(
    llm=None,
    system_prompt: str | None = None,
    max_turns: int | None = None,
    tool_registry=None,
    *,
    use_reasoning: bool = False,
    intent: IntentResult | None = None,
):
    """
    工厂函数：创建可调用的交易助手实例。

    Args:
        llm: HelloAgentsLLM 实例；若为 None 则按 use_reasoning 选择模型。
        system_prompt: 覆盖默认 system prompt；None 使用 TRADING_SYSTEM_PROMPT。
        max_turns: 最大 tool-use 轮数；None 时复杂意图用 reasoning 轮数。
        tool_registry: 可选，在此注册表上追加 trading 工具；None 则新建。
        use_reasoning: True 时使用 LLM_REASONING_MODEL_ID 并附加深度分析提示。
        intent: 可选意图结果，用于拼 system 补充说明。

    Returns:
        TradingAgent 实例，可调用 .run(messages) 得到最终回复。
    """
    if llm is None:
        llm = build_trading_llm(use_reasoning=use_reasoning)

    prompt = system_prompt or TRADING_SYSTEM_PROMPT
    if use_reasoning:
        prompt = (prompt or "") + "\n" + TRADING_REASONING_PROMPT_EXTRA
        if intent is not None:
            prompt += f"\n【识别意图】{intent.intent}（{intent.reason}）\n"

    turns = max_turns
    if turns is None and use_reasoning:
        turns = get_reasoning_max_turns()

    return TradingAgent(
        llm=llm,
        tool_registry=tool_registry,
        system_prompt=prompt,
        max_turns=turns,
        enable_thinking=use_reasoning,
    )


__all__ = [
    "TradingAgent",
    "create_trading_assistant",
    "build_trading_llm",
    "build_intent_llm",
    "classify_trading_intent",
    "IntentResult",
    "TRADING_SYSTEM_PROMPT",
    "TRADING_REASONING_PROMPT_EXTRA",
    "get_trading_tool_schemas",
    "GET_BALANCE_SCHEMA",
    "PREVIEW_TX_SCHEMA",
    "REQUEST_SIGN_SCHEMA",
    "SWAP_INTENT_SCHEMA",
    "build_sol_usdc_swap_intent",
    "build_usdc_sol_swap_intent",
    "build_swap_intent",
    "normalize_swap_intent",
    "SOL_MINT",
    "USDC_MINT",
    "USDT_MINT",
    "JUP_MINT",
    "MINT_BY_SYMBOL",
    "ChainBalanceTool",
    "PreviewTxTool",
    "RequestSignTool",
    "get_enabled_chain_ids",
    "get_confirm_before_tx",
    "get_max_turns",
    "get_reasoning_max_turns",
    "get_fast_model_id",
    "get_reasoning_model_id",
    "get_intent_llm_model_id",
    "get_intent_llm_base_url",
    "get_intent_llm_api_key",
]
