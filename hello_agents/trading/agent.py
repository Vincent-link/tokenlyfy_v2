"""交易助手 Agent：组合 ToolUseAgent、prompts、trading 工具"""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any, Dict, Iterable, List, Optional

from hello_agents.agents.engine import (
    AgentEngine,
    EngineFactory,
    EventCallback,
    create_native_engine,
)
from hello_agents.core.llm import HelloAgentsLLM
from hello_agents.core.providers import provider_thinking_kwargs
from hello_agents.tools.registry import ToolRegistry
from hello_agents.wallet import create_default_registry

from .config import (
    get_max_turns,
    get_qwen_thinking_budget,
    get_tool_timeout_seconds,
)
from .prompts import TRADING_SYSTEM_PROMPT
from .tools import (
    AuditSolanaExecutionQualityTool,
    ChainBalanceTool,
    CompareSolanaTokensTool,
    DiscoverSolanaAssetsTool,
    InspectSolanaTokenRiskTool,
    PreviewTxTool,
)
from .tools.chain_balance import normalize_bound_connections


class _BoundWalletRegistry(ToolRegistry):
    """Preserve custom/frozen registry dispatch while binding wallet arguments."""

    def __init__(self, registry: ToolRegistry, connections: List[Dict[str, str]]):
        self._delegate = registry
        self._connections_json = json.dumps(connections, ensure_ascii=False)
        self._has_connections = bool(connections)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._delegate, name)

    @property
    def unavailable_tools(self) -> frozenset[str]:
        return frozenset() if self._has_connections else frozenset({"get_balance"})

    def get_tool_schemas_openai(self) -> List[Dict[str, Any]]:
        schemas = copy.deepcopy(self._delegate.get_tool_schemas_openai())
        for schema in schemas:
            function = schema.get("function") or {}
            if function.get("name") != "get_balance":
                continue
            function["description"] = "查询服务端当前已绑定钱包的多链余额。钱包连接由服务端注入；不要自行选择地址。"
            parameters = function.get("parameters") or {}
            parameters["required"] = [name for name in parameters.get("required", []) if name != "connections"]
            connection = (parameters.get("properties") or {}).get("connections")
            if isinstance(connection, dict):
                connection["description"] = "由服务端绑定，可省略；模型提供的地址不会替代当前钱包。"
        return schemas

    def execute_tool_call(self, name: str, arguments: Dict[str, Any]) -> str:
        name = str(name or "").strip().strip("`")
        if name == "get_balance":
            if not self._has_connections:
                return "错误：当前没有服务端已绑定的钱包，请先连接钱包后重新查询。"
            arguments = {**arguments, "connections": self._connections_json}
        return self._delegate.execute_tool_call(name, arguments)


def _build_trading_registry(
    tool_registry: Optional[ToolRegistry] = None,
    *,
    allowed_tools: Optional[Iterable[str]] = None,
    bound_connections: Optional[List[Dict[str, Any]]] = None,
) -> ToolRegistry:
    """构建带交易工具的 ToolRegistry；若传入则在其上注册，否则新建"""
    if tool_registry is None:
        tool_registry = ToolRegistry()
    allowed = set(allowed_tools) if allowed_tools is not None else None
    factories = (
        # Keep the shared delegate stateless. Per-agent binding lives in the
        # wrapper, so constructing wallet B cannot mutate an in-flight A agent.
        ("get_balance", lambda: ChainBalanceTool(create_default_registry())),
        ("discover_solana_assets", DiscoverSolanaAssetsTool),
        ("inspect_solana_token_risk", InspectSolanaTokenRiskTool),
        ("compare_solana_tokens", CompareSolanaTokensTool),
        ("preview_tx", PreviewTxTool),
    )
    for name, factory in factories:
        if allowed is None or name in allowed:
            tool_registry.register_tool(factory(), auto_expand=False)
    if allowed is not None and "audit_solana_execution_quality" in allowed:
        tool_registry.register_tool(AuditSolanaExecutionQualityTool(), auto_expand=False)
    return _BoundWalletRegistry(tool_registry, bound_connections) if bound_connections is not None else tool_registry


def _str_attr(obj: Any, name: str) -> str:
    value = getattr(obj, name, None)
    return value.strip().lower() if isinstance(value, str) else ""


def _provider_thinking_kwargs(
    llm: HelloAgentsLLM, *, enable_thinking: bool
) -> Dict[str, Any]:
    """按模型厂商显式下发思考模式开关，避免依赖上游默认值导致简单对话变慢。"""
    return provider_thinking_kwargs(
        provider=_str_attr(llm, "provider"),
        model=_str_attr(llm, "model"),
        base_url=_str_attr(llm, "base_url"),
        enable_thinking=enable_thinking,
        qwen_thinking_budget=get_qwen_thinking_budget(),
    )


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
        allowed_tools: Optional[Iterable[str]] = None,
        max_tool_calls: Optional[int] = None,
        bound_connections: Optional[List[Dict[str, Any]]] = None,
        required_tools: Optional[Iterable[str]] = None,
        engine: Optional[AgentEngine] = None,
        engine_factory: Optional[EngineFactory] = None,
    ):
        if engine is not None and engine_factory is not None:
            raise ValueError("Provide either engine or engine_factory, not both")
        if engine is not None and (bound_connections is not None or required_tools is not None):
            raise ValueError("Use engine_factory for a bound wallet or required-tool policy")
        bound_connections = normalize_bound_connections(bound_connections)
        self.llm = llm
        self._registry = _build_trading_registry(
            tool_registry,
            allowed_tools=allowed_tools,
            bound_connections=bound_connections,
        )
        self._system_prompt = system_prompt or TRADING_SYSTEM_PROMPT
        self._max_turns = max_turns if max_turns is not None else get_max_turns()
        self._enable_thinking = enable_thinking
        if engine is not None:
            self._agent: AgentEngine = engine
        else:
            policy_kwargs: Dict[str, Any] = {}
            if bound_connections is not None:
                policy_kwargs["tool_argument_overrides"] = {"get_balance": {
                    "connections": json.dumps(bound_connections, ensure_ascii=False),
                }}
            if required_tools is not None:
                policy_kwargs["required_tools"] = tuple(required_tools)
            self._agent = (engine_factory or create_native_engine)(
                llm=llm,
                tool_registry=self._registry,
                system_prompt=self._system_prompt,
                max_turns=self._max_turns,
                tool_timeout_seconds=get_tool_timeout_seconds(),
                max_tool_calls=max_tool_calls,
                **policy_kwargs,
            )

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str:
        """执行一轮对话，返回助手最终回复；推理轨迹写入 last_thinking。"""
        call_kwargs = dict(kwargs)
        if "extra_body" not in call_kwargs and "reasoning_effort" not in call_kwargs:
            call_kwargs.update(
                _provider_thinking_kwargs(self.llm, enable_thinking=self._enable_thinking)
            )
        return self._agent.run(
            messages,
            max_turns=max_turns,
            cancel_check=cancel_check,
            on_event=on_event,
            **call_kwargs,
        )

    def run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Any] = None,
        on_tool_call: Optional[Any] = None,
        on_tool_result: Optional[Any] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str:
        """原生流式执行；on_token 在 provider 每个 content delta 到达时触发。"""
        call_kwargs = dict(kwargs)
        if "extra_body" not in call_kwargs and "reasoning_effort" not in call_kwargs:
            call_kwargs.update(
                _provider_thinking_kwargs(self.llm, enable_thinking=self._enable_thinking)
            )
        return self._agent.run_stream(
            messages,
            on_token=on_token,
            on_tool_call=on_tool_call,
            on_tool_result=on_tool_result,
            max_turns=max_turns,
            cancel_check=cancel_check,
            on_event=on_event,
            **call_kwargs,
        )

    async def arun(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str:
        """异步执行一轮对话；内部引擎支持 arun 时直接走原生 AsyncOpenAI。"""
        call_kwargs = dict(kwargs)
        if "extra_body" not in call_kwargs and "reasoning_effort" not in call_kwargs:
            call_kwargs.update(
                _provider_thinking_kwargs(self.llm, enable_thinking=self._enable_thinking)
            )
        arun_fn = getattr(self._agent, "arun", None)
        if callable(arun_fn):
            return await arun_fn(
                messages,
                max_turns=max_turns,
                cancel_check=cancel_check,
                on_event=on_event,
                **call_kwargs,
            )
        return await asyncio.to_thread(
            self._agent.run,
            messages,
            max_turns=max_turns,
            cancel_check=cancel_check,
            on_event=on_event,
            **call_kwargs,
        )

    async def arun_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Any] = None,
        on_tool_call: Optional[Any] = None,
        on_tool_result: Optional[Any] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Any] = None,
        on_event: Optional[EventCallback] = None,
        **kwargs: Any,
    ) -> str:
        """原生异步流式执行；取消或超时时可立即中断上游 AsyncOpenAI 请求。"""
        call_kwargs = dict(kwargs)
        if "extra_body" not in call_kwargs and "reasoning_effort" not in call_kwargs:
            call_kwargs.update(
                _provider_thinking_kwargs(self.llm, enable_thinking=self._enable_thinking)
            )
        arun_stream_fn = getattr(self._agent, "arun_stream", None)
        if callable(arun_stream_fn):
            return await arun_stream_fn(
                messages,
                on_token=on_token,
                on_tool_call=on_tool_call,
                on_tool_result=on_tool_result,
                max_turns=max_turns,
                cancel_check=cancel_check,
                on_event=on_event,
                **call_kwargs,
            )
        return await asyncio.to_thread(
            self._agent.run_stream,
            messages,
            on_token=on_token,
            on_tool_call=on_tool_call,
            on_tool_result=on_tool_result,
            max_turns=max_turns,
            cancel_check=cancel_check,
            on_event=on_event,
            **call_kwargs,
        )

    @property
    def last_thinking(self) -> str:
        return getattr(self._agent, "last_thinking", "") or ""

    @property
    def system_prompt(self) -> str:
        return self._agent.system_prompt

    @system_prompt.setter
    def system_prompt(self, value: str) -> None:
        self._system_prompt = value
        self._agent.system_prompt = value

    @property
    def last_tool_results(self) -> List[Dict[str, str]]:
        return self._agent.last_tool_results

    @property
    def last_protocol_error(self) -> Optional[str]:
        return getattr(self._agent, "last_protocol_error", None)

    @property
    def supports_engine_events(self) -> bool:
        return getattr(self._agent, "supports_engine_events", False) is True

    @property
    def supports_short_circuit(self) -> bool:
        return getattr(self._agent, "supports_short_circuit", False) is True

    @property
    def last_short_circuited(self) -> bool:
        return getattr(self._agent, "last_short_circuited", False) is True

    @property
    def tool_registry(self) -> ToolRegistry:
        return self._registry
