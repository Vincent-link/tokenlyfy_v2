"""交易助手 Agent：组合 ToolUseAgent、prompts、trading 工具"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from hello_agents.agents.tool_use_agent import ToolUseAgent
from hello_agents.core.llm import HelloAgentsLLM
from hello_agents.tools.registry import ToolRegistry
from hello_agents.wallet import create_default_registry

from .config import get_max_turns
from .prompts import TRADING_SYSTEM_PROMPT
from .tools import (
    ChainBalanceTool,
    CompareSolanaTokensTool,
    DiscoverSolanaAssetsTool,
    InspectSolanaTokenRiskTool,
    PreviewTxTool,
)


def _build_trading_registry(tool_registry: Optional[ToolRegistry] = None) -> ToolRegistry:
    """构建带交易工具的 ToolRegistry；若传入则在其上注册，否则新建"""
    if tool_registry is None:
        tool_registry = ToolRegistry()
    wallet_registry = create_default_registry()
    tool_registry.register_tool(ChainBalanceTool(wallet_registry), auto_expand=False)
    tool_registry.register_tool(DiscoverSolanaAssetsTool(), auto_expand=False)
    tool_registry.register_tool(InspectSolanaTokenRiskTool(), auto_expand=False)
    tool_registry.register_tool(CompareSolanaTokensTool(), auto_expand=False)
    tool_registry.register_tool(PreviewTxTool(), auto_expand=False)
    return tool_registry


def _deepseek_thinking_kwargs(llm: HelloAgentsLLM) -> Dict[str, Any]:
    """启用 DeepSeek V4 thinking，以便响应含 reasoning_content。"""
    provider = (getattr(llm, "provider", None) or "").lower()
    model = (getattr(llm, "model", None) or "").lower()
    if provider != "deepseek" and "deepseek" not in model:
        return {}
    return {
        "extra_body": {
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
        }
    }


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
        *,
        enable_thinking: bool = False,
    ):
        self.llm = llm
        self._registry = _build_trading_registry(tool_registry)
        self._system_prompt = system_prompt or TRADING_SYSTEM_PROMPT
        self._max_turns = max_turns if max_turns is not None else get_max_turns()
        self._enable_thinking = enable_thinking
        self._agent = ToolUseAgent(
            llm=llm,
            tool_registry=self._registry,
            system_prompt=self._system_prompt,
            max_turns=self._max_turns,
        )

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        **kwargs: Any,
    ) -> str:
        """执行一轮对话，返回助手最终回复；推理轨迹写入 last_thinking。"""
        call_kwargs = dict(kwargs)
        if self._enable_thinking and "extra_body" not in call_kwargs:
            call_kwargs.update(_deepseek_thinking_kwargs(self.llm))
        return self._agent.run(
            messages,
            max_turns=max_turns,
            cancel_check=cancel_check,
            **call_kwargs,
        )

    def run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Any] = None,
        on_tool_call: Optional[Any] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        **kwargs: Any,
    ) -> str:
        """原生流式执行；on_token 在 provider 每个 content delta 到达时触发。"""
        call_kwargs = dict(kwargs)
        if self._enable_thinking and "extra_body" not in call_kwargs:
            call_kwargs.update(_deepseek_thinking_kwargs(self.llm))
        return self._agent.run_stream(
            messages,
            on_token=on_token,
            on_tool_call=on_tool_call,
            max_turns=max_turns,
            cancel_check=cancel_check,
            **call_kwargs,
        )

    @property
    def last_thinking(self) -> str:
        return getattr(self._agent, "last_thinking", "") or ""

    @property
    def tool_registry(self) -> ToolRegistry:
        return self._registry
