"""链上交易助手：多链余额、交易预览与签名提醒"""

from __future__ import annotations

import os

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
    is_gemini_endpoint,
)
from .intent import (
    INTENT_ALLOCATION,
    INTENT_ASSET_DISCOVERY,
    INTENT_BALANCE,
    INTENT_CONCEPT,
    INTENT_PORTFOLIO,
    INTENT_RISK,
    INTENT_STRATEGY,
    INTENT_TOKEN_DETAIL,
    IntentResult,
    aclassify_trading_intent,
    classify_trading_intent,
)
from .prompts import TRADING_REASONING_PROMPT_EXTRA, TRADING_SYSTEM_PROMPT
from .schemas import (
    GET_BALANCE_SCHEMA,
    PREVIEW_TX_SCHEMA,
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
from .tools import ChainBalanceTool, PreviewTxTool


_INTENT_TOOL_POLICY: dict[str, tuple[frozenset[str], int]] = {
    INTENT_BALANCE: (frozenset({"get_balance"}), 1),
    INTENT_PORTFOLIO: (frozenset({"get_balance"}), 1),
    INTENT_TOKEN_DETAIL: (frozenset({"inspect_solana_token_risk"}), 1),
    INTENT_RISK: (
        frozenset({"inspect_solana_token_risk", "compare_solana_tokens"}),
        1,
    ),
    INTENT_ASSET_DISCOVERY: (
        frozenset({"discover_solana_assets", "compare_solana_tokens"}),
        2,
    ),
    INTENT_ALLOCATION: (
        frozenset(
            {"get_balance", "discover_solana_assets", "compare_solana_tokens"}
        ),
        3,
    ),
    INTENT_STRATEGY: (frozenset({"get_balance"}), 1),
    # Every other classified intent, especially concept_explanation, is a
    # no-tool route. Quotes/swaps/status/deposits are handled deterministically
    # by the API orchestration layer rather than by this generic agent.
}


def get_intent_tool_policy(intent_name: str | None) -> tuple[frozenset[str] | None, int | None]:
    """Return the hard tool allowlist and total call budget for one intent.

    ``None`` keeps the legacy unrestricted registry for direct library callers
    that did not classify an intent. A classified but unmapped intent receives
    an empty registry, so a model cannot opportunistically query wallet data.
    """

    if intent_name is None:
        return None, None
    if intent_name == INTENT_CONCEPT:
        return frozenset(), 0
    allowed, budget = _INTENT_TOOL_POLICY.get(intent_name, (frozenset(), 0))
    if (
        os.getenv("EXECUTION_AUDIT_ENABLED", "").strip().lower() in {"1", "true", "yes"}
        and intent_name in {INTENT_TOKEN_DETAIL, INTENT_RISK}
    ):
        allowed = allowed | {"audit_solana_execution_quality"}
    return allowed, budget


def build_trading_llm(*, use_reasoning: bool = False):
    """按意图选择快速模型或推理模型。"""
    from hello_agents.core.llm import HelloAgentsLLM

    model = get_reasoning_model_id() if use_reasoning else get_fast_model_id()
    if is_gemini_endpoint(os.getenv("LLM_BASE_URL"), model):
        return HelloAgentsLLM(model=model)
    if use_reasoning:
        # 推理模型温度略低，利于稳妥分析
        return HelloAgentsLLM(model=model, temperature=0.4)
    return HelloAgentsLLM(model=model, temperature=0.7)


def create_trading_assistant(
    llm=None,
    system_prompt: str | None = None,
    max_turns: int | None = None,
    tool_registry=None,
    *,
    use_reasoning: bool = False,
    intent: IntentResult | None = None,
    bound_connections: list[dict] | None = None,
    required_tools=None,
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

    allowed_tools, tool_call_budget = get_intent_tool_policy(
        intent.intent if intent is not None else None
    )
    if tool_call_budget is not None:
        policy_turn_cap = max(1, tool_call_budget + 1)
        turns = min(turns, policy_turn_cap) if turns is not None else policy_turn_cap

    return TradingAgent(
        llm=llm,
        tool_registry=tool_registry,
        system_prompt=prompt,
        max_turns=turns,
        enable_thinking=use_reasoning,
        allowed_tools=allowed_tools,
        max_tool_calls=tool_call_budget,
        bound_connections=bound_connections,
        required_tools=required_tools,
    )


__all__ = [
    "TradingAgent",
    "create_trading_assistant",
    "build_trading_llm",
    "build_intent_llm",
    "aclassify_trading_intent",
    "classify_trading_intent",
    "IntentResult",
    "TRADING_SYSTEM_PROMPT",
    "TRADING_REASONING_PROMPT_EXTRA",
    "GET_BALANCE_SCHEMA",
    "PREVIEW_TX_SCHEMA",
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
    "get_enabled_chain_ids",
    "get_confirm_before_tx",
    "get_max_turns",
    "get_reasoning_max_turns",
    "get_intent_tool_policy",
    "get_fast_model_id",
    "get_reasoning_model_id",
    "get_intent_llm_model_id",
    "get_intent_llm_base_url",
    "get_intent_llm_api_key",
]
