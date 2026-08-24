"""
Tool-Use Agent：结构化 tool calling 循环，供交易助手等复用。

输入 messages、可选 tool_registry，循环：LLM 请求 → 解析 tool_calls → 执行工具 → 追加 tool 结果 → 再请求，
直到无 tool_calls 或达到 max_turns；支持 cancel_check。
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from ..core.llm import HelloAgentsLLM
from ..tools.registry import ToolRegistry


def _extract_content(msg_content: Any) -> str:
    if msg_content is None:
        return ""
    if isinstance(msg_content, str):
        return msg_content
    if isinstance(msg_content, list):
        return "".join(
            getattr(it, "text", None) or (it.get("text") if isinstance(it, dict) else "") or ""
            for it in msg_content
        )
    return str(msg_content)


def _extract_reasoning(message: Any) -> str:
    return HelloAgentsLLM.extract_reasoning_content(message)


def _parse_arguments(arguments: Optional[str]) -> Dict[str, Any]:
    if not arguments:
        return {}
    try:
        out = json.loads(arguments)
        return out if isinstance(out, dict) else {}
    except json.JSONDecodeError:
        return {}


def _join_thinking(parts: List[str]) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def _supports_method(instance: Any, name: str) -> bool:
    """MagicMock 会伪造任意属性；只接受类方法或实例显式注入的方法。"""
    if callable(getattr(type(instance), name, None)):
        return True
    values = getattr(instance, "__dict__", None) or {}
    return callable(values.get(name))


class ToolUseAgent:
    """
    通用 Tool-Use 循环：messages in → 带 tools 的 LLM 调用 → 执行 tool_calls → 再调用 → messages out。
    不继承 Agent，便于无状态、多轮由调用方维护 messages。
    """

    def __init__(
        self,
        llm: HelloAgentsLLM,
        tool_registry: Optional[ToolRegistry] = None,
        system_prompt: Optional[str] = None,
        max_turns: int = 10,
    ):
        self.llm = llm
        self.tool_registry = tool_registry
        self.system_prompt = system_prompt or ""
        self.max_turns = max_turns
        # 最近一次 run 收集到的推理/工具轨迹（供 API 展示「思考过程」）
        self.last_thinking: str = ""

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        **kwargs: Any,
    ) -> str:
        """
        执行 tool-use 循环，返回最终 assistant 文本。

        Args:
            messages: OpenAI 格式消息列表（可含 system/user/assistant/tool）。
            max_turns: 最大工具调用轮数，默认使用构造时的值。
            cancel_check: 每轮开始前调用，若返回 True 则中止并返回当前内容或空。
            tool_choice: 传给 LLM 的 tool_choice，默认 "auto"。
            **kwargs: 透传给 llm.invoke_with_tools / invoke_message。

        Returns:
            最后一轮 assistant 的 content 文本；若被 cancel 且无内容则返回空字符串。
            同时写入 self.last_thinking（reasoning_content + 可选工具步骤摘要）。
        """
        self.last_thinking = ""
        thinking_parts: List[str] = []
        tool_trace: List[str] = []

        turns_limit = max_turns if max_turns is not None else self.max_turns
        if self.system_prompt and (not messages or messages[0].get("role") != "system"):
            messages = [{"role": "system", "content": self.system_prompt}] + list(messages)
        msgs = list(messages)

        tools = []
        if self.tool_registry:
            tools = self.tool_registry.get_tool_schemas_openai()

        if not tools:
            # 无工具：优先 invoke_message 以捕获 reasoning_content
            # 注意：MagicMock 会自动创建属性，故仅在类上定义或实例 __dict__ 显式赋值时使用
            use_invoke_message = callable(getattr(type(self.llm), "invoke_message", None))
            if not use_invoke_message:
                inst = getattr(self.llm, "__dict__", None) or {}
                use_invoke_message = callable(inst.get("invoke_message"))
            if use_invoke_message:
                msg = self.llm.invoke_message(msgs, **kwargs)
                reasoning = _extract_reasoning(msg)
                if reasoning:
                    thinking_parts.append(reasoning)
                self.last_thinking = _join_thinking(thinking_parts)
                return _extract_content(getattr(msg, "content", None)).strip()
            out = self.llm.invoke(msgs, **kwargs)
            return _extract_content(out) if isinstance(out, str) else _extract_content(getattr(out, "content", out))

        turn = 0
        final_content = ""

        while turn < turns_limit:
            if cancel_check and cancel_check():
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return final_content.strip()

            response = self.llm.invoke_with_tools(
                msgs,
                tools=tools,
                tool_choice="none" if turn >= turns_limit - 1 else tool_choice,
                **kwargs,
            )
            content = _extract_content(getattr(response, "content", None))
            reasoning = _extract_reasoning(response)
            if reasoning:
                thinking_parts.append(reasoning)
            tool_calls = list(getattr(response, "tool_calls", None) or [])

            if not tool_calls:
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return content.strip()

            # 追加 assistant 消息（含 tool_calls）；DeepSeek V4 要求回传 reasoning_content
            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": content or None}
            if reasoning:
                assistant_msg["reasoning_content"] = reasoning
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": getattr(tc, "type", "function"),
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments if hasattr(tc.function, "arguments") else "",
                    },
                }
                for tc in tool_calls
            ]
            msgs.append(assistant_msg)

            for tc in tool_calls:
                name = tc.function.name
                args = _parse_arguments(
                    tc.function.arguments if hasattr(tc.function, "arguments") else ""
                )
                result = self.tool_registry.execute_tool_call(name, args)
                tool_trace.append(f"→ 调用工具 {name}")
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

            final_content = content
            turn += 1

        # 已达最大轮数且上一轮仍有 tool_calls：再调一次强制不要工具，取最终回复
        if turn >= turns_limit and tools:
            last = self.llm.invoke_with_tools(msgs, tools=tools, tool_choice="none", **kwargs)
            final_content = _extract_content(getattr(last, "content", None))
            reasoning = _extract_reasoning(last)
            if reasoning:
                thinking_parts.append(reasoning)

        self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
        return final_content.strip()

    def run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Callable[[str], None]] = None,
        on_tool_call: Optional[Callable[[str], None]] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        **kwargs: Any,
    ) -> str:
        """执行原生流式 tool-use 循环，provider delta 会立即交给 on_token。

        工具调用本身仍需完整收集参数后执行；最后一轮自然语言回答不再等待
        完整 message 生成后切块。若底层 LLM 未实现流接口，则兼容回退到整段输出。
        """
        self.last_thinking = ""
        thinking_parts: List[str] = []
        tool_trace: List[str] = []
        visible_parts: List[str] = []

        def emit(delta: str) -> None:
            if not delta:
                return
            visible_parts.append(delta)
            if on_token:
                on_token(delta)

        turns_limit = max_turns if max_turns is not None else self.max_turns
        if self.system_prompt and (not messages or messages[0].get("role") != "system"):
            messages = [{"role": "system", "content": self.system_prompt}] + list(messages)
        msgs = list(messages)
        tools = self.tool_registry.get_tool_schemas_openai() if self.tool_registry else []

        if not tools:
            if _supports_method(self.llm, "invoke_message_stream"):
                message = self.llm.invoke_message_stream(
                    msgs,
                    on_content=emit,
                    cancel_check=cancel_check,
                    **kwargs,
                )
            else:
                message = self.llm.invoke_message(msgs, **kwargs)
                emit(_extract_content(getattr(message, "content", None)))
            reasoning = _extract_reasoning(message)
            if reasoning:
                thinking_parts.append(reasoning)
            self.last_thinking = _join_thinking(thinking_parts)
            return "".join(visible_parts).strip()

        turn = 0
        final_content = ""
        while turn < turns_limit:
            if cancel_check and cancel_check():
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return "".join(visible_parts).strip() or final_content.strip()

            choice = "none" if turn >= turns_limit - 1 else tool_choice
            streamed = _supports_method(self.llm, "invoke_with_tools_stream")
            if streamed:
                response = self.llm.invoke_with_tools_stream(
                    msgs,
                    tools=tools,
                    tool_choice=choice,
                    on_content=emit,
                    cancel_check=cancel_check,
                    **kwargs,
                )
            else:
                response = self.llm.invoke_with_tools(
                    msgs,
                    tools=tools,
                    tool_choice=choice,
                    **kwargs,
                )
                emit(_extract_content(getattr(response, "content", None)))

            content = _extract_content(getattr(response, "content", None))
            reasoning = _extract_reasoning(response)
            if reasoning:
                thinking_parts.append(reasoning)
            tool_calls = list(getattr(response, "tool_calls", None) or [])
            if not tool_calls:
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return "".join(visible_parts).strip() or content.strip()

            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": content or None}
            if reasoning:
                assistant_msg["reasoning_content"] = reasoning
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": getattr(tc, "type", "function"),
                    "function": {
                        "name": tc.function.name,
                        "arguments": getattr(tc.function, "arguments", "") or "",
                    },
                }
                for tc in tool_calls
            ]
            msgs.append(assistant_msg)

            for tc in tool_calls:
                name = tc.function.name
                if on_tool_call:
                    on_tool_call(name)
                args = _parse_arguments(getattr(tc.function, "arguments", "") or "")
                result = self.tool_registry.execute_tool_call(name, args)
                tool_trace.append(f"→ 调用工具 {name}")
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

            # 极少数 provider 会在 tool_calls 前输出一句过渡语；保留到可见答案并分段。
            if content.strip():
                emit("\n\n")
            final_content = content
            turn += 1

        if tools:
            if _supports_method(self.llm, "invoke_with_tools_stream"):
                last = self.llm.invoke_with_tools_stream(
                    msgs,
                    tools=tools,
                    tool_choice="none",
                    on_content=emit,
                    cancel_check=cancel_check,
                    **kwargs,
                )
            else:
                last = self.llm.invoke_with_tools(
                    msgs,
                    tools=tools,
                    tool_choice="none",
                    **kwargs,
                )
                emit(_extract_content(getattr(last, "content", None)))
            final_content = _extract_content(getattr(last, "content", None))
            reasoning = _extract_reasoning(last)
            if reasoning:
                thinking_parts.append(reasoning)

        self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
        return "".join(visible_parts).strip() or final_content.strip()
