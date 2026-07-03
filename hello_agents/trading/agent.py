"""交易助手 Agent：组合 ToolUseAgent、prompts、trading 工具"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from hello_agents.agents.tool_use_agent import ToolUseAgent
from hello_agents.core.llm import HelloAgentsLLM
from hello_agents.tools.registry import ToolRegistry
from hello_agents.wallet import create_default_registry

from .config import get_max_turns
from .prompts import TRADING_SYSTEM_PROMPT
from .tools import ChainBalanceTool, PreviewTxTool, RequestSignTool
from .tools.transaction import TX_CARD_MARKER


def _build_trading_registry(tool_registry: Optional[ToolRegistry] = None) -> ToolRegistry:
    """构建带交易工具的 ToolRegistry；若传入则在其上注册，否则新建"""
    if tool_registry is None:
        tool_registry = ToolRegistry()
    wallet_registry = create_default_registry()
    tool_registry.register_tool(ChainBalanceTool(wallet_registry), auto_expand=False)
    tool_registry.register_tool(PreviewTxTool(), auto_expand=False)
    tool_registry.register_tool(RequestSignTool(), auto_expand=False)
    return tool_registry


class TradingAgent:
    """
    链上交易助手：多链余额查询、交易预览与签名提醒。
    内部使用 ToolUseAgent + 专用 system prompt 与 trading 工具。
    """

    def __init__(
        self,
        llm: HelloAgentsLLM,
        tool_registry: Optional[ToolRegistry] = None,
        system_prompt: Optional[str] = None,
        max_turns: Optional[int] = None,
    ):
        self.llm = llm
        self._registry = _build_trading_registry(tool_registry)
        self._system_prompt = system_prompt or TRADING_SYSTEM_PROMPT
        self._max_turns = max_turns if max_turns is not None else get_max_turns()
        self._agent = ToolUseAgent(
            llm=llm,
            tool_registry=self._registry,
            system_prompt=self._system_prompt,
            max_turns=self._max_turns,
            preserve_tool_markers=(TX_CARD_MARKER,),
        )

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        **kwargs: Any,
    ) -> str:
        """执行一轮对话，返回助手最终回复"""
        return self._agent.run(
            messages,
            max_turns=max_turns,
            cancel_check=cancel_check,
            tool_choice=kwargs.pop("tool_choice", "auto"),
            **kwargs,
        )

    @property
    def tool_registry(self) -> ToolRegistry:
        return self._registry
