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


def _parse_arguments(arguments: Optional[str]) -> Dict[str, Any]:
    if not arguments:
        return {}
    try:
        out = json.loads(arguments)
        return out if isinstance(out, dict) else {}
    except json.JSONDecodeError:
        return {}


def _preserve_tool_markers(
    final_content: str,
    msgs: List[Dict[str, Any]],
    markers: tuple[str, ...],
) -> str:
    """若工具结果含结构化 marker 但最终回复未带上，则追加（供前端解析交易卡片等）。"""
    out = final_content
    for marker in markers:
        if marker in out:
            continue
        for msg in msgs:
            if msg.get("role") != "tool":
                continue
            content = str(msg.get("content") or "")
            if marker not in content:
                continue
            _, _, tail = content.partition(marker)
            payload = tail.strip()
            if payload:
                out = out.rstrip() + f"\n{marker}{payload}"
                break
    return out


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
        preserve_tool_markers: tuple[str, ...] = (),
    ):
        self.llm = llm
        self.tool_registry = tool_registry
        self.system_prompt = system_prompt or ""
        self.max_turns = max_turns
        self.preserve_tool_markers = preserve_tool_markers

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
            **kwargs: 透传给 llm.invoke_with_tools。

        Returns:
            最后一轮 assistant 的 content 文本；若被 cancel 且无内容则返回空字符串。
        """
        turns_limit = max_turns if max_turns is not None else self.max_turns
        if self.system_prompt and (not messages or messages[0].get("role") != "system"):
            messages = [{"role": "system", "content": self.system_prompt}] + list(messages)
        msgs = list(messages)

        tools = []
        if self.tool_registry:
            tools = self.tool_registry.get_tool_schemas_openai()

        if not tools:
            # 无工具：单次调用
            out = self.llm.invoke(msgs, **kwargs)
            return _extract_content(out) if isinstance(out, str) else _extract_content(getattr(out, "content", out))

        turn = 0
        final_content = ""

        while turn < turns_limit:
            if cancel_check and cancel_check():
                return final_content.strip()

            response = self.llm.invoke_with_tools(
                msgs,
                tools=tools,
                tool_choice="none" if turn >= turns_limit - 1 else tool_choice,
                **kwargs,
            )
            content = _extract_content(getattr(response, "content", None))
            tool_calls = list(getattr(response, "tool_calls", None) or [])

            if not tool_calls:
                final = content.strip()
                if self.preserve_tool_markers:
                    final = _preserve_tool_markers(final, msgs, self.preserve_tool_markers)
                return final

            # 追加 assistant 消息（含 tool_calls）
            assistant_msg: Dict[str, Any] = {"role": "assistant", "content": content or None}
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

        final = final_content.strip()
        if self.preserve_tool_markers:
            final = _preserve_tool_markers(final, msgs, self.preserve_tool_markers)
        return final
