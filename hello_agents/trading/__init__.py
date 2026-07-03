"""链上交易助手：多链余额、交易预览与签名提醒"""

from .agent import TradingAgent
from .config import get_enabled_chain_ids, get_confirm_before_tx, get_max_turns
from .intent_router import (
    classify_trading_intent,
    get_chat_model,
    get_reason_model,
    intent_routing_enabled,
    resolve_trading_route,
)
from .prompts import TRADING_SYSTEM_PROMPT
from .schemas import get_trading_tool_schemas, GET_BALANCE_SCHEMA, PREVIEW_TX_SCHEMA, REQUEST_SIGN_SCHEMA
from .tools import ChainBalanceTool, PreviewTxTool, RequestSignTool


def create_trading_assistant(
    llm=None,
    system_prompt: str | None = None,
    max_turns: int | None = None,
    tool_registry=None,
    *,
    use_tools: bool = True,
):
    """
    工厂函数：创建可调用的交易助手实例。

    Args:
        llm: HelloAgentsLLM 实例；若为 None 则从默认配置创建（需环境变量）。
        system_prompt: 覆盖默认 system prompt；None 使用 TRADING_SYSTEM_PROMPT。
        max_turns: 最大 tool-use 轮数；None 使用 config.get_max_turns()。
        tool_registry: 可选，在此注册表上追加 trading 工具；None 则新建。
        use_tools: 为 False 时不注册链上工具（供 reasoner / 简单闲聊路径使用）。

    Returns:
        TradingAgent 实例，可调用 .run(messages) 得到最终回复。
    """
    if llm is None:
        from hello_agents.core.llm import HelloAgentsLLM
        llm = HelloAgentsLLM()
    registry = tool_registry
    if not use_tools:
        from hello_agents.tools.registry import ToolRegistry
        registry = ToolRegistry()
    return TradingAgent(
        llm=llm,
        tool_registry=registry,
        system_prompt=system_prompt,
        max_turns=max_turns,
    )


__all__ = [
    "TradingAgent",
    "create_trading_assistant",
    "TRADING_SYSTEM_PROMPT",
    "classify_trading_intent",
    "resolve_trading_route",
    "get_chat_model",
    "get_reason_model",
    "intent_routing_enabled",
    "get_trading_tool_schemas",
    "GET_BALANCE_SCHEMA",
    "PREVIEW_TX_SCHEMA",
    "REQUEST_SIGN_SCHEMA",
    "ChainBalanceTool",
    "PreviewTxTool",
    "RequestSignTool",
    "get_enabled_chain_ids",
    "get_confirm_before_tx",
    "get_max_turns",
]
