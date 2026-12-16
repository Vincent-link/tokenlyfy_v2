"""
Tool-Use Agent：结构化 tool calling 循环，供交易助手等复用。

输入 messages、可选 tool_registry，循环：LLM 请求 → 解析 tool_calls → 执行工具 → 追加 tool 结果 → 再请求，
直到无 tool_calls 或达到 max_turns；支持 cancel_check。
"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from ..core.llm import HelloAgentsLLM
from ..observability.noa_trace import get_active_noa_trace
from ..tools.registry import ToolRegistry
from .engine import EventCallback, RunEvents


def _configured_tool_max_concurrency() -> int:
    try:
        value = int(os.getenv("TRADING_TOOL_MAX_CONCURRENCY", "32"))
    except (TypeError, ValueError):
        value = 32
    return max(4, min(256, value))


# Shared across agent instances/requests. A timed-out synchronous operation may
# still be running: its slot is held until the actual underlying call exits.
_TOOL_WORKER_SLOTS = threading.BoundedSemaphore(_configured_tool_max_concurrency())

TOOL_PROTOCOL_RECOVERY_REPLY = (
    "这次未能完成所需的只读数据查询，暂时无法给出已核实的结果。"
    "请重新查询当前钱包或资产；不要依据本次结果进行资金操作。"
)
_TOOL_PROTOCOL_CORRECTION = (
    "上一条回复为空或没有完成有效的结构化工具调用。正文中的函数名、代码或声称已查询都不算工具结果。"
    "需要数据时仅使用本轮仍提供的只读 tools/function calling 接口；已有证据时给出非空说明，资料不足则明确失败。"
    "不要输出可执行代码、猜测工具名称或创建资金操作。"
    "钱包连接如已由服务端绑定，应省略 connections，不能从用户正文选择其他钱包。"
    "这是唯一一次协议纠正机会。"
)
_READ_ONLY_REPAIR_TOOLS = frozenset({
    "get_balance", "inspect_solana_token_risk", "discover_solana_assets",
    "compare_solana_tokens", "preview_tx",
})
# Provider protocol serialization is not a final answer or an executable call.
# These are finite protocol delimiters, not natural-language intent patterns.
_TOOL_PROTOCOL_TEXT_PREFIXES = (
    "<tool_call>", "</tool_call>", "<tool_calls>", "</tool_calls>",
    "<|tool_call|>", "<|tool_calls|>", "<function=",
)


def _tool_call_name(call: Any) -> str:
    value = getattr(getattr(call, "function", None), "name", None)
    return value if isinstance(value, str) else ""


def _invalid_tool_calls(calls: list[Any], names: set[str]) -> bool:
    return any(not _tool_call_name(call).strip() or _tool_call_name(call) not in names for call in calls)


def _call_text_prefix(content: str) -> str:
    text = content.lstrip()
    if text.startswith("```"):
        text = text[3:].lstrip()
        if "\n" in text and text.split("\n", 1)[0].strip() in {"python", "py", "json", "javascript", "xml"}:
            text = text.split("\n", 1)[1].lstrip()
        elif "\n" not in text and any(language.startswith(text) for language in ("python", "py", "json", "javascript", "xml")):
            return ""
    elif text.startswith("`"):
        text = text.lstrip("`").lstrip()
    for prefix in ("functions.", "function.", "tools.", "tool."):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def is_tool_protocol_artifact(content: str) -> bool:
    """Identify serialized protocol prefixes without parsing or executing them."""
    text = _call_text_prefix(content).strip()
    return any(
        text.startswith(marker) or (len(text) >= 5 and marker.startswith(text))
        for marker in _TOOL_PROTOCOL_TEXT_PREFIXES
    )


def _is_pseudo_tool_call(content: str, names: set[str]) -> bool:
    text = _call_text_prefix(content)
    return is_tool_protocol_artifact(content) or any(re.match(rf"{re.escape(name)}\s*\(", text) for name in names)


class _ProtocolTokenGate:
    """Hold ambiguous prefixes or a response awaiting protocol validation.

    Nothing here parses or executes model-produced code. Tool-capable responses
    are released only after validation, retaining provider chunk boundaries.
    """

    def __init__(self, emit: Callable[[str], None], names: set[str], *, hold: bool):
        self.emit, self.names, self.hold = emit, names, hold
        self.parts: List[str] = []
        self.released = False

    def push(self, delta: str) -> None:
        if not delta:
            return
        if self.released:
            self.emit(delta)
            return
        self.parts.append(delta)
        text = "".join(self.parts)
        prefix = _call_text_prefix(text).strip()
        possible_call = not prefix or any(name.startswith(prefix) for name in self.names)
        possible_qualifier = any(p.startswith(text.lstrip()) for p in ("functions.", "function.", "tools.", "tool.", "```"))
        possible_protocol = any(marker.startswith(prefix) for marker in _TOOL_PROTOCOL_TEXT_PREFIXES)
        if not self.hold and not possible_call and not possible_qualifier and not possible_protocol and not _is_pseudo_tool_call(text, self.names):
            self.release()

    def release(self) -> None:
        if not self.released:
            for part in self.parts:
                self.emit(part)
            self.parts.clear()
            self.released = True


class _ToolResult(str):
    def __new__(cls, value: str, status: str):
        result = super().__new__(cls, value)
        result.status = status
        return result


def _result_status(result: str, tool_name: Optional[str] = None) -> str:
    if isinstance(result, _ToolResult):
        return result.status
    if not isinstance(result, str):
        return "error"
    if result.lstrip().lower().startswith(("错误", "error", "[wallet_balance_query_failed]")):
        return "error"
    # Legacy/frozen balance adapters return AggregatedBalance.to_summary()
    # directly. Its error section follows wallet headings, including when only
    # one of several wallets failed; neither case is complete balance evidence.
    if tool_name == "get_balance" and (
        not result.strip()
        or result.strip() == "无连接"
        or re.search(r"(?m)^错误\s*[:：]", result)
        or re.search(r"(?m)^\[[^\]\n]+\][^\n]*[:：]\s*未获取到余额\s*$", result)
    ):
        return "error"
    try:
        payload = json.loads(result)
        if isinstance(payload, dict) and payload.get("ok") is False:
            return "error"
    except (TypeError, ValueError):
        pass
    return "success"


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


def _parse_arguments(arguments: Optional[str]) -> Optional[Dict[str, Any]]:
    """Reject malformed/non-object arguments rather than executing an empty dict."""
    if not isinstance(arguments, str) or not arguments.strip():
        return None

    def reject_constant(_value: str) -> None:
        raise ValueError("Non-finite JSON number")

    try:
        out = json.loads(arguments, parse_constant=reject_constant)
        return out if isinstance(out, dict) else None
    except (ValueError, TypeError, RecursionError):
        return None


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

    supports_engine_events = True
    supports_short_circuit = True

    def __init__(
        self,
        llm: HelloAgentsLLM,
        tool_registry: Optional[ToolRegistry] = None,
        system_prompt: Optional[str] = None,
        max_turns: int = 10,
        tool_timeout_seconds: Optional[float] = None,
        max_tool_calls: Optional[int] = None,
        required_tools: Optional[Iterable[str]] = None,
        tool_argument_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    ):
        self.llm = llm
        self.tool_registry = tool_registry
        self.system_prompt = system_prompt or ""
        self.max_turns = max_turns
        self.tool_timeout_seconds = tool_timeout_seconds
        if max_tool_calls is not None and max_tool_calls < 0:
            raise ValueError("max_tool_calls must be non-negative")
        self.max_tool_calls = max_tool_calls
        self.required_tools = frozenset(required_tools or [])
        self.tool_argument_overrides = copy.deepcopy(tool_argument_overrides or {})
        self.last_protocol_error: Optional[str] = None
        self.last_short_circuited: bool = False
        # 最近一次 run 收集到的推理/工具轨迹（供 API 展示「思考过程」）
        self.last_thinking: str = ""
        # 最近一次 run 的原始工具结果。调用方可从中提取并持久化经过白名单
        # 校验的结构化字段；不要把这份原始数据直接暴露给前端。
        self.last_tool_results: List[Dict[str, str]] = []

    def _required_tools_missing(self) -> set[str]:
        successful = {
            row["name"] for row in self.last_tool_results
            if _result_status(row["result"], row["name"]) == "success"
        }
        return self.required_tools - successful

    def _protocol_failure(self) -> str:
        self.last_protocol_error = "TOOL_EVIDENCE_UNAVAILABLE"
        return TOOL_PROTOCOL_RECOVERY_REPLY

    def _required_policy_available(self, names: set[str]) -> bool:
        unavailable = set(getattr(self.tool_registry, "unavailable_tools", ()) or ())
        return not self.required_tools or (
            self.required_tools <= (names - unavailable) and self.max_tool_calls != 0
        )

    def _execute_tool_call(
        self,
        name: str,
        arguments: Dict[str, Any],
        *,
        call_id: str = "",
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        trace = get_active_noa_trace()
        if trace is None:
            return self._execute_tool_call_untraced(
                name,
                arguments,
                cancel_check=cancel_check,
            )

        pending = trace.start_tool_call(call_id, name, arguments)
        try:
            result = self._execute_tool_call_untraced(
                name,
                arguments,
                cancel_check=cancel_check,
            )
        except BaseException as exc:
            trace.finish_tool_call(pending, exception=exc)
            raise
        trace.finish_tool_call(pending, result=result)
        return result

    def _execute_tool_call_untraced(
        self,
        name: str,
        arguments: Dict[str, Any],
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> str:
        """Bound waiting for a synchronous tool; this cannot interrupt its work.

        Many chain providers expose several upstream RPC/metadata calls behind one
        tool.  A timeout on each HTTP request is not a total deadline: retries and
        sequential enrichment can otherwise keep a chat turn open for minutes.
        The worker is daemonized because Python cannot safely interrupt a blocking
        third-party call; the underlying HTTP clients still retain their own
        request-level timeouts.
        """
        if cancel_check and cancel_check():
            return _ToolResult("错误：工具调用已取消。", "cancelled")
        if self.tool_registry is None:
            return f"错误：未找到名为 '{name}' 的工具。"
        timeout = self.tool_timeout_seconds
        if timeout is None or timeout <= 0:
            result = self.tool_registry.execute_tool_call(name, arguments)
            if cancel_check and cancel_check():
                return _ToolResult("错误：工具调用已取消。", "cancelled")
            return result

        slots = _TOOL_WORKER_SLOTS
        if not slots.acquire(blocking=False):
            return _ToolResult("错误：工具执行容量暂满，请稍后重试。", "denied")

        completed: queue.Queue[str] = queue.Queue(maxsize=1)

        def execute() -> None:
            try:
                # Cancellation may arrive between creating and starting a worker.
                if cancel_check and cancel_check():
                    result = _ToolResult("错误：工具调用已取消。", "cancelled")
                else:
                    result = self.tool_registry.execute_tool_call(name, arguments)
                completed.put_nowait(result)
            except BaseException:
                completed.put_nowait(
                    _ToolResult("错误：工具执行发生内部异常，请稍后重试。", "error")
                )
            finally:
                slots.release()

        worker = threading.Thread(
            target=execute,
            name="agent-tool-worker",
            daemon=True,
        )
        try:
            worker.start()
        except BaseException:
            slots.release()
            raise
        deadline = time.monotonic() + timeout
        while True:
            if cancel_check and cancel_check():
                return _ToolResult("错误：工具调用已取消。", "cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _ToolResult(
                    f"错误：工具响应超时（超过 {timeout:g} 秒）。"
                    "请基于会话中已同步的数据继续回答，并明确实时查询暂不可用。",
                    "timeout",
                )
            try:
                result = completed.get(timeout=min(0.1, remaining))
                if cancel_check and cancel_check():
                    return _ToolResult("错误：工具调用已取消。", "cancelled")
                if time.monotonic() >= deadline:
                    return _ToolResult("错误：工具响应超时，已丢弃迟到结果。", "timeout")
                return result
            except queue.Empty:
                continue

    def _invoke_run(
        self,
        implementation: Callable[..., str],
        messages: List[Dict[str, Any]],
        *,
        on_event: Optional[EventCallback],
        cancel_check: Optional[Callable[[], bool]],
        **kwargs: Any,
    ) -> str:
        events = RunEvents(on_event, set())
        events.emit("run_started")
        cancelled = False

        def is_cancelled() -> bool:
            nonlocal cancelled
            cancelled = cancelled or bool(cancel_check and cancel_check())
            return cancelled

        try:
            schemas = (
                self.tool_registry.get_tool_schemas_openai()
                if self.tool_registry else []
            )
            events.known_tools = {schema["function"]["name"] for schema in schemas}
            result = implementation(
                messages, cancel_check=is_cancelled, _events=events, **kwargs
            )
        except BaseException:
            events.finish(
                "run_cancelled" if cancelled else "run_failed",
                "cancelled" if cancelled else "error",
            )
            raise
        events.finish(
            "run_cancelled" if cancelled else ("run_failed" if self.last_protocol_error else "run_completed"),
            "cancelled" if cancelled else ("error" if self.last_protocol_error else "success"),
        )
        return result

    def _dispatch_tool(
        self,
        name: str,
        raw_arguments: Optional[str],
        *,
        call_id: str,
        denied: bool,
        cancel_check: Optional[Callable[[], bool]],
        events: RunEvents,
        on_tool_call: Optional[Callable[[str], None]] = None,
        protocol_invalid: bool = False,
    ) -> str:
        started = time.monotonic()
        # Provider IDs may be empty or reused across turns. Public telemetry
        # correlates one dispatch, while model messages and audit traces retain
        # the provider ID unchanged. RunEvents hashes this unique identity.
        event_call_id = f"{events.run_id}:{events.sequence + 1}:{call_id}"
        events.emit("tool_started", tool_name=name, call_id=event_call_id)
        try:
            args = _parse_arguments(raw_arguments)
            dispatched = False
            if cancel_check and cancel_check():
                result = _ToolResult("错误：工具调用已取消。", "cancelled")
            elif protocol_invalid:
                result = _ToolResult("错误：未找到有效的已允许工具调用，本轮调用未执行。", "denied")
            elif args is None:
                result = _ToolResult(
                    "错误：工具参数必须是有效的 JSON 对象，未执行调用。", "denied"
                )
            elif denied:
                result = _ToolResult(
                    "错误：本次请求的链上工具调用预算已用完。"
                    "请仅基于已经取得的证据回答，并明确仍未知的数据。",
                    "denied",
                )
            elif name not in events.known_tools:
                result = _ToolResult("错误：未找到请求的工具。", "denied")
            else:
                # Trusted server overrides are applied before trace capture and
                # registry dispatch. Model JSON never chooses a bound wallet.
                args = {**args, **copy.deepcopy(self.tool_argument_overrides.get(name, {}))}
                if on_tool_call:
                    on_tool_call(name)
                dispatched = True
                result = self._execute_tool_call(
                    name, args, call_id=call_id, cancel_check=cancel_check
                )
            if not dispatched:
                # Denials are attempted calls too. Preserve evaluation evidence
                # through the existing trace sanitizer without dispatching the
                # registry or retaining malformed raw argument text.
                trace = get_active_noa_trace()
                if trace is not None:
                    pending = trace.start_tool_call(call_id, name, args or {})
                    trace.finish_tool_call(pending, result=result)
        except BaseException:
            events.emit(
                "tool_completed", tool_name=name, call_id=event_call_id, status="error",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
            raise
        events.emit(
            "tool_completed", tool_name=name, call_id=event_call_id,
            status=_result_status(result, name),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        return result

    def _reject_protocol_batch(self, calls: list[Any], *, events: RunEvents, cancel_check: Optional[Callable[[], bool]]) -> None:
        # Reject the entire ambiguous batch before entering any registry. Never
        # repair an empty name by reading code/arguments or guessing intent.
        for call in calls:
            if cancel_check and cancel_check():
                return
            name = _tool_call_name(call)
            result = self._dispatch_tool(name, None, call_id=str(getattr(call, "id", "") or ""),
                denied=True, protocol_invalid=True, cancel_check=cancel_check, events=events)
            self.last_tool_results.append({"name": name, "result": result})

    def run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        on_event: Optional[EventCallback] = None,
        short_circuit_check: Optional[Callable[[List[Dict[str, str]]], Optional[str]]] = None,
        **kwargs: Any,
    ) -> str:
        """Run the native loop with optional non-authoritative lifecycle telemetry."""
        return self._invoke_run(
            self._run, messages, on_event=on_event, cancel_check=cancel_check,
            max_turns=max_turns, tool_choice=tool_choice,
            short_circuit_check=short_circuit_check, **kwargs,
        )

    def _run(
        self,
        messages: List[Dict[str, Any]],
        *,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        short_circuit_check: Optional[Callable[[List[Dict[str, str]]], Optional[str]]] = None,
        _events: RunEvents,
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
        self.last_tool_results = []
        self.last_protocol_error = None
        self.last_short_circuited = False
        if cancel_check and cancel_check():
            return ""
        thinking_parts: List[str] = []
        tool_trace: List[str] = []
        tool_calls_used = 0

        turns_limit = max_turns if max_turns is not None else self.max_turns
        if self.system_prompt and (not messages or messages[0].get("role") != "system"):
            messages = [{"role": "system", "content": self.system_prompt}] + list(messages)
        msgs = list(messages)

        tools = []
        if self.tool_registry:
            tools = self.tool_registry.get_tool_schemas_openai()
        names = {tool["function"]["name"] for tool in tools}
        if not self._required_policy_available(names):
            return self._protocol_failure()

        if not tools:
            # 无工具：优先 invoke_message 以捕获 reasoning_content
            # 注意：MagicMock 会自动创建属性，故仅在类上定义或实例 __dict__ 显式赋值时使用
            use_invoke_message = callable(getattr(type(self.llm), "invoke_message", None))
            if not use_invoke_message:
                inst = getattr(self.llm, "__dict__", None) or {}
                use_invoke_message = callable(inst.get("invoke_message"))
            for _attempt in range(2):
                if use_invoke_message:
                    msg = self.llm.invoke_message(msgs, **kwargs)
                    reasoning = _extract_reasoning(msg)
                    if reasoning:
                        thinking_parts.append(reasoning)
                    content = _extract_content(getattr(msg, "content", None))
                else:
                    out = self.llm.invoke(msgs, **kwargs)
                    content = _extract_content(out) if isinstance(out, str) else _extract_content(getattr(out, "content", out))
                if cancel_check and cancel_check():
                    return ""
                self.last_thinking = _join_thinking(thinking_parts)
                if content.strip() and not is_tool_protocol_artifact(content):
                    return content.strip()
                msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
            return self._protocol_failure()

        turn = 0
        final_content = ""
        repair_used = False
        repair_pending = False

        while turn < turns_limit:
            if cancel_check and cancel_check():
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return final_content.strip()

            choice = tool_choice if repair_pending else ("none" if turn >= turns_limit - 1 else tool_choice)
            repair_pending = False
            request_tools = [tool for tool in tools if not repair_used or tool["function"]["name"] in _READ_ONLY_REPAIR_TOOLS]
            if repair_used and (not request_tools or (self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls)):
                choice = "none"
            response = self.llm.invoke_with_tools(
                msgs,
                tools=request_tools,
                tool_choice=choice,
                **kwargs,
            )
            if cancel_check and cancel_check():
                return final_content.strip()
            content = _extract_content(getattr(response, "content", None))
            reasoning = _extract_reasoning(response)
            if reasoning:
                thinking_parts.append(reasoning)
            tool_calls = list(getattr(response, "tool_calls", None) or [])

            permitted_names = names if not repair_used else names & _READ_ONLY_REPAIR_TOOLS
            if repair_used and choice == "none":
                permitted_names = set()
            if tool_calls and _invalid_tool_calls(tool_calls, permitted_names):
                self._reject_protocol_batch(tool_calls, events=_events, cancel_check=cancel_check)
                if cancel_check and cancel_check():
                    return ""
                if repair_used:
                    return self._protocol_failure()
                repair_used = repair_pending = True
                msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
                continue

            if not tool_calls:
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                if not content.strip() or self._required_tools_missing() or _is_pseudo_tool_call(content, names):
                    has_budget = self.max_tool_calls is None or tool_calls_used < self.max_tool_calls
                    if not repair_used and ((has_budget and tool_choice != "none") or not content.strip() or is_tool_protocol_artifact(content)):
                        repair_used = True
                        repair_pending = True
                        msgs.extend([{"role": "assistant", "content": content}, {"role": "user", "content": _TOOL_PROTOCOL_CORRECTION}])
                        continue  # One extra model request; never execute text.
                    return self._protocol_failure()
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
                if cancel_check and cancel_check():
                    return final_content.strip()
                name = tc.function.name
                denied = self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls
                result = self._dispatch_tool(
                    name,
                    getattr(tc.function, "arguments", None),
                    call_id=tc.id,
                    denied=denied,
                    cancel_check=cancel_check,
                    events=_events,
                )
                if not denied:
                    tool_calls_used += 1
                if cancel_check and cancel_check():
                    return final_content.strip()
                tool_trace.append(f"→ 工具 {name}：{_result_status(result, name)}")
                self.last_tool_results.append({"name": name, "result": result})
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

            if self._required_tools_missing() and self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls:
                return self._protocol_failure()

            if (
                short_circuit_check is not None
                and not self._required_tools_missing()
                and not (cancel_check and cancel_check())
            ):
                short_reply = short_circuit_check(list(self.last_tool_results))
                if isinstance(short_reply, str) and short_reply.strip():
                    self.last_short_circuited = True
                    self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                    return short_reply.strip()

            final_content = "" if _is_pseudo_tool_call(content, names) else content
            turn += 1

        # 已达最大轮数且上一轮仍有 tool_calls：再调一次强制不要工具，取最终回复
        for _attempt in range(2):
            if cancel_check and cancel_check():
                return final_content.strip()
            last = self.llm.invoke_with_tools(msgs, tools=[tool for tool in tools if not repair_used or tool["function"]["name"] in _READ_ONLY_REPAIR_TOOLS], tool_choice="none", **kwargs)
            if cancel_check and cancel_check():
                return final_content.strip()
            final_content = _extract_content(getattr(last, "content", None))
            reasoning = _extract_reasoning(last)
            if reasoning:
                thinking_parts.append(reasoning)
            last_calls = list(getattr(last, "tool_calls", None) or [])
            if last_calls:
                # tool_choice=none is a terminal protocol boundary: preserve
                # attempted calls but never dispatch them, even valid names.
                self._reject_protocol_batch(last_calls, events=_events, cancel_check=cancel_check)
            if cancel_check and cancel_check():
                return ""
            self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
            invalid_final = not final_content.strip() or last_calls or self._required_tools_missing() or _is_pseudo_tool_call(final_content, names)
            if not invalid_final:
                return final_content.strip()
            final_content = ""
            if repair_used:
                break
            repair_used = True
            msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
        return self._protocol_failure()

    def run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Callable[[str], None]] = None,
        on_tool_call: Optional[Callable[[str], None]] = None,
        on_tool_result: Optional[Callable[[str, str], None]] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        on_event: Optional[EventCallback] = None,
        short_circuit_check: Optional[Callable[[List[Dict[str, str]]], Optional[str]]] = None,
        **kwargs: Any,
    ) -> str:
        """Stream provider content, retaining all legacy callback contracts."""
        return self._invoke_run(
            self._run_stream, messages, on_event=on_event,
            cancel_check=cancel_check, on_token=on_token,
            on_tool_call=on_tool_call, on_tool_result=on_tool_result,
            max_turns=max_turns, tool_choice=tool_choice,
            short_circuit_check=short_circuit_check, **kwargs,
        )

    def _run_stream(
        self,
        messages: List[Dict[str, Any]],
        *,
        on_token: Optional[Callable[[str], None]] = None,
        on_tool_call: Optional[Callable[[str], None]] = None,
        on_tool_result: Optional[Callable[[str, str], None]] = None,
        max_turns: Optional[int] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        tool_choice: str | Dict[str, Any] = "auto",
        short_circuit_check: Optional[Callable[[List[Dict[str, str]]], Optional[str]]] = None,
        _events: RunEvents,
        **kwargs: Any,
    ) -> str:
        """执行原生流式 tool-use 循环，验证协议后按 provider 分块释放正文。

        工具调用响应的正文先缓冲，防止无效调用或空最终回答泄漏为成功答案。
        若底层 LLM 未实现流接口，则兼容回退到整段输出。
        """
        self.last_thinking = ""
        self.last_tool_results = []
        self.last_protocol_error = None
        self.last_short_circuited = False
        if cancel_check and cancel_check():
            return ""
        thinking_parts: List[str] = []
        tool_trace: List[str] = []
        tool_calls_used = 0
        visible_parts: List[str] = []

        def emit(delta: str) -> None:
            if not delta or (cancel_check and cancel_check()):
                return
            visible_parts.append(delta)
            if on_token:
                on_token(delta)

        turns_limit = max_turns if max_turns is not None else self.max_turns
        if self.system_prompt and (not messages or messages[0].get("role") != "system"):
            messages = [{"role": "system", "content": self.system_prompt}] + list(messages)
        msgs = list(messages)
        tools = self.tool_registry.get_tool_schemas_openai() if self.tool_registry else []
        names = {tool["function"]["name"] for tool in tools}
        if not self._required_policy_available(names):
            reply = self._protocol_failure()
            emit(reply)
            return reply

        if not tools:
            for _attempt in range(2):
                gate = _ProtocolTokenGate(emit, set(), hold=False)
                if _supports_method(self.llm, "invoke_message_stream"):
                    message = self.llm.invoke_message_stream(msgs, on_content=gate.push, cancel_check=cancel_check, **kwargs)
                else:
                    message = self.llm.invoke_message(msgs, **kwargs)
                    gate.push(_extract_content(getattr(message, "content", None)))
                if cancel_check and cancel_check():
                    return "".join(visible_parts).strip()
                content = _extract_content(getattr(message, "content", None))
                reasoning = _extract_reasoning(message)
                if reasoning:
                    thinking_parts.append(reasoning)
                self.last_thinking = _join_thinking(thinking_parts)
                if content.strip() and not is_tool_protocol_artifact(content):
                    gate.release()
                    return "".join(visible_parts).strip() or content.strip()
                msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
            reply = self._protocol_failure()
            emit(reply)
            return reply

        turn = 0
        final_content = ""
        repair_used = False
        repair_pending = False
        while turn < turns_limit:
            if cancel_check and cancel_check():
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                return "".join(visible_parts).strip() or final_content.strip()

            choice = tool_choice if repair_pending else ("none" if turn >= turns_limit - 1 else tool_choice)
            repair_pending = False
            request_tools = [tool for tool in tools if not repair_used or tool["function"]["name"] in _READ_ONLY_REPAIR_TOOLS]
            if repair_used and (not request_tools or (self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls)):
                choice = "none"
            # A tool-call response is not user-facing final text until its
            # structured protocol is validated. Preserve chunk boundaries,
            # but never leak text from an invalid tool-call response.
            token_gate = _ProtocolTokenGate(emit, names, hold=True)
            streamed = _supports_method(self.llm, "invoke_with_tools_stream")
            if streamed:
                response = self.llm.invoke_with_tools_stream(
                    msgs,
                    tools=request_tools,
                    tool_choice=choice,
                    on_content=token_gate.push,
                    cancel_check=cancel_check,
                    **kwargs,
                )
            else:
                response = self.llm.invoke_with_tools(
                    msgs,
                    tools=request_tools,
                    tool_choice=choice,
                    **kwargs,
                )
                token_gate.push(_extract_content(getattr(response, "content", None)))

            if cancel_check and cancel_check():
                return "".join(visible_parts).strip() or final_content.strip()
            content = _extract_content(getattr(response, "content", None))
            reasoning = _extract_reasoning(response)
            if reasoning:
                thinking_parts.append(reasoning)
            tool_calls = list(getattr(response, "tool_calls", None) or [])
            permitted_names = names if not repair_used else names & _READ_ONLY_REPAIR_TOOLS
            if repair_used and choice == "none":
                permitted_names = set()
            if tool_calls and _invalid_tool_calls(tool_calls, permitted_names):
                self._reject_protocol_batch(tool_calls, events=_events, cancel_check=cancel_check)
                if cancel_check and cancel_check():
                    return "".join(visible_parts).strip()
                if repair_used:
                    reply = self._protocol_failure()
                    emit(reply)
                    return reply
                repair_used = repair_pending = True
                msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
                continue
            if not tool_calls:
                self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                if not content.strip() or self._required_tools_missing() or _is_pseudo_tool_call(content, names):
                    has_budget = self.max_tool_calls is None or tool_calls_used < self.max_tool_calls
                    if not repair_used and ((has_budget and tool_choice != "none") or not content.strip() or is_tool_protocol_artifact(content)):
                        repair_used = True
                        repair_pending = True
                        msgs.extend([{"role": "assistant", "content": content}, {"role": "user", "content": _TOOL_PROTOCOL_CORRECTION}])
                        continue
                    reply = self._protocol_failure()
                    emit(reply)
                    return reply
                token_gate.release()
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
                if cancel_check and cancel_check():
                    return "".join(visible_parts).strip() or final_content.strip()
                name = tc.function.name
                denied = self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls
                result = self._dispatch_tool(
                    name,
                    getattr(tc.function, "arguments", None),
                    call_id=tc.id,
                    denied=denied,
                    cancel_check=cancel_check,
                    events=_events,
                    on_tool_call=on_tool_call,
                )
                if not denied:
                    tool_calls_used += 1
                if cancel_check and cancel_check():
                    return "".join(visible_parts).strip() or final_content.strip()
                tool_trace.append(f"→ 工具 {name}：{_result_status(result, name)}")
                self.last_tool_results.append({"name": name, "result": result})
                if on_tool_result:
                    on_tool_result(name, result)
                msgs.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

            if self._required_tools_missing() and self.max_tool_calls is not None and tool_calls_used >= self.max_tool_calls:
                reply = self._protocol_failure()
                emit(reply)
                return reply

            if (
                short_circuit_check is not None
                and not self._required_tools_missing()
                and not (cancel_check and cancel_check())
            ):
                short_reply = short_circuit_check(list(self.last_tool_results))
                if isinstance(short_reply, str) and short_reply.strip():
                    self.last_short_circuited = True
                    self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
                    cleaned_reply = short_reply.strip()
                    emit(cleaned_reply)
                    return cleaned_reply

            # A tool transition is not a final answer and must not mask a later
            # empty or invalid final response.
            final_content = "" if _is_pseudo_tool_call(content, names) else content
            turn += 1

        for _attempt in range(2):
            if cancel_check and cancel_check():
                return "".join(visible_parts).strip() or final_content.strip()
            token_gate = _ProtocolTokenGate(emit, names, hold=True)
            request_tools = [tool for tool in tools if not repair_used or tool["function"]["name"] in _READ_ONLY_REPAIR_TOOLS]
            if _supports_method(self.llm, "invoke_with_tools_stream"):
                last = self.llm.invoke_with_tools_stream(
                    msgs,
                    tools=request_tools,
                    tool_choice="none",
                    on_content=token_gate.push,
                    cancel_check=cancel_check,
                    **kwargs,
                )
            else:
                last = self.llm.invoke_with_tools(
                    msgs,
                    tools=request_tools,
                    tool_choice="none",
                    **kwargs,
                )
                token_gate.push(_extract_content(getattr(last, "content", None)))
            if cancel_check and cancel_check():
                return "".join(visible_parts).strip() or final_content.strip()
            final_content = _extract_content(getattr(last, "content", None))
            reasoning = _extract_reasoning(last)
            if reasoning:
                thinking_parts.append(reasoning)
            last_calls = list(getattr(last, "tool_calls", None) or [])
            if last_calls:
                self._reject_protocol_batch(last_calls, events=_events, cancel_check=cancel_check)
            if cancel_check and cancel_check():
                return "".join(visible_parts).strip()
            self.last_thinking = _join_thinking(thinking_parts) or _join_thinking(tool_trace)
            invalid_final = not final_content.strip() or last_calls or self._required_tools_missing() or _is_pseudo_tool_call(final_content, names)
            if not invalid_final:
                token_gate.release()
                return "".join(visible_parts).strip() or final_content.strip()
            final_content = ""
            if repair_used:
                break
            repair_used = True
            msgs.append({"role": "user", "content": _TOOL_PROTOCOL_CORRECTION})
        reply = self._protocol_failure()
        emit(reply)
        return reply
