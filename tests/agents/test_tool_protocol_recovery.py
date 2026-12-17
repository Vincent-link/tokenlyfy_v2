"""A text function call is never execution evidence, including during streaming."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from hello_agents.agents.tool_use_agent import (
    TOOL_PROTOCOL_RECOVERY_REPLY, ToolUseAgent, is_tool_protocol_artifact,
)
from hello_agents.tools.registry import ToolRegistry
from hello_agents.wallet import AggregatedBalance, ChainBalance, ChainId, Connection, NativeBalance


def response(content="", calls=()):
    return SimpleNamespace(content=content, reasoning_content="", tool_calls=list(calls))


def call(name="get_balance", arguments='{"input":"current"}'):
    return SimpleNamespace(id="call", type="function", function=SimpleNamespace(name=name, arguments=arguments))


class QueueLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.on_reply = None
        self.chunk_size = 3

    def invoke_with_tools(self, messages, **kwargs):
        self.calls.append((json.loads(json.dumps(messages)), dict(kwargs)))
        result = self.replies.pop(0)
        if self.on_reply:
            self.on_reply()
        return result

    def invoke_with_tools_stream(self, messages, **kwargs):
        result = self.invoke_with_tools(messages, **kwargs)
        # Deliberately split the tool name, fenced code and invocation prefix.
        for index in range(0, len(result.content), self.chunk_size):
            kwargs["on_content"](result.content[index:index + self.chunk_size])
        return result


class PlainQueueLLM(QueueLLM):
    def invoke_message(self, messages, **kwargs):
        return self.invoke_with_tools(messages, **kwargs)

    def invoke_message_stream(self, messages, **kwargs):
        return self.invoke_with_tools_stream(messages, **kwargs)


def build(replies, *, required=True, budget=1, turns=2, tool_result="current balance: 1.250001 USDC"):
    registry = ToolRegistry()
    executed = []
    def balance(value):
        executed.append(value)
        return tool_result
    registry.register_function("get_balance", "read balance", balance)
    llm = QueueLLM(replies)
    agent = ToolUseAgent(llm, registry, max_turns=turns, max_tool_calls=budget,
        required_tools=["get_balance"] if required else None)
    return agent, llm, executed


def invoke(agent, method, **kwargs):
    tokens = []
    if method == "run_stream":
        kwargs["on_token"] = tokens.append
    result = getattr(agent, method)([{"role": "user", "content": "查当前钱包余额"}], **kwargs)
    return result, "".join(tokens)


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("fake", ['get_balance(connections="old-wallet")', '```python\nget_balance(__import__("os").system("never execute this"))\n```', "余额是旧钱包的 12 USDC。"])
def test_missing_evidence_gets_exactly_one_protocol_repair(method, fake):
    agent, llm, executed = build([response(fake), response(calls=[call()]), response("余额已核实为 1.250001 USDC。")])
    result, streamed = invoke(agent, method)
    assert result == "余额已核实为 1.250001 USDC。"
    assert len(llm.calls) == 3  # two normal requests plus one bounded correction
    assert executed == ["current"]
    assert agent.last_protocol_error is None
    assert "结构化工具调用" in llm.calls[1][0][-1]["content"]
    if method == "run_stream":
        assert streamed == result
        assert fake not in streamed


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_second_pseudo_call_is_recoverable_error_without_execution(method):
    agent, llm, executed = build([response('get_balance("A")'), response('get_balance("B")'), response("must never reach")])
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert agent.last_protocol_error == "TOOL_EVIDENCE_UNAVAILABLE"
    assert len(llm.calls) == 2
    assert not executed and not agent.last_tool_results
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_pseudo_call_guard_also_works_without_required_tool_policy(method):
    agent, llm, executed = build([response('tools.get_balance("A")'), response('get_balance("B")')], required=False)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert not executed
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("fake", ['`get_balance("A")`', '```get_balance("A")```', '```python\nget_balance("A")\n```'])
def test_single_character_stream_chunks_do_not_leak_function_code(fake):
    agent, llm, executed = build([response(fake), response(fake)], required=False)
    llm.chunk_size = 1
    result, streamed = invoke(agent, "run_stream")
    assert result == streamed == TOOL_PROTOCOL_RECOVERY_REPLY
    assert not executed


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_negated_explanation_is_not_treated_as_executable_call(method):
    text = "不要把 get_balance(...) 文本当成已经完成查询的证据。"
    agent, llm, executed = build([response(text)], required=False)
    result, streamed = invoke(agent, method)
    assert result == text and len(llm.calls) == 1 and not executed
    if method == "run_stream":
        assert streamed == text


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_cancellation_after_pseudo_reply_suppresses_repair_and_tokens(method):
    cancelled = threading.Event()
    agent, llm, executed = build([response('get_balance("A")'), response(calls=[call()])])
    llm.on_reply = cancelled.set
    result, streamed = invoke(agent, method, cancel_check=cancelled.is_set)
    assert result == streamed == ""
    assert len(llm.calls) == 1 and not executed


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("tool_result", ["错误：余额服务不可用。", "[WALLET_BALANCE_QUERY_FAILED] 查询余额失败。", '{"ok":false,"error":"upstream unavailable"}'])
def test_failed_required_tool_does_not_spend_another_model_request(method, tool_result):
    agent, llm, executed = build([response(calls=[call()]), response("invented balance")], tool_result=tool_result)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 1 and executed == ["current"]
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("partial,with_error", [(False, True), (False, False), (True, True), (True, False)])
def test_real_aggregate_failure_summary_never_satisfies_required_balance(method, partial, with_error):
    current = Connection(chain_id=ChainId.SOLANA, address="synthetic-wallet-current")
    other = Connection(chain_id=ChainId.SOLANA, address="synthetic-wallet-other")
    aggregate = AggregatedBalance(
        connections=[current, other] if partial else [current],
        by_chain={f"solana:{current.address}": ChainBalance(
            chain_id=ChainId.SOLANA, address=current.address,
            native=NativeBalance(symbol="SOL", amount_raw="2000000000", amount_human="2"),
        )} if partial else {},
        errors=["RPC unavailable"] if with_error else [],
    )
    agent, llm, executed = build([response(calls=[call()]), response("invented complete balance")], tool_result=aggregate.to_summary())
    events = []
    result, streamed = invoke(agent, method, on_event=events.append)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert agent._required_tools_missing() == {"get_balance"}
    assert len(llm.calls) == 1 and executed == ["current"]
    assert any(row.get("type") == "tool_completed" and row.get("status") == "error" for row in events)
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_required_tool_outside_allowlist_or_zero_budget_never_calls_model(method):
    agent, llm, executed = build([], budget=0)
    assert invoke(agent, method)[0] == TOOL_PROTOCOL_RECOVERY_REPLY
    assert not llm.calls and not executed
    agent.max_tool_calls = 1
    agent.required_tools = frozenset({"send_transaction"})
    assert invoke(agent, method)[0] == TOOL_PROTOCOL_RECOVERY_REPLY
    assert not llm.calls and not executed


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_correction_does_not_expand_tool_budget(method):
    agent, llm, executed = build([response('get_balance("A")'), response(calls=[call(), call()]), response("核实完成")])
    assert invoke(agent, method)[0] == "核实完成"
    assert executed == ["current"]
    assert "预算已用完" in agent.last_tool_results[1]["result"]


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_explicit_tool_choice_none_does_not_repair_or_execute(method):
    agent, llm, executed = build([response('get_balance("A")')], required=False)
    result, _ = invoke(agent, method, tool_choice="none")
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 1 and not executed


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_correction_gets_tool_choice_even_at_final_turn_cap(method):
    agent, llm, executed = build([response('get_balance("A")'), response(calls=[call()]), response("已核实")], turns=1)
    assert invoke(agent, method)[0] == "已核实"
    assert [kwargs["tool_choice"] for _, kwargs in llm.calls] == ["none", "auto", "none"]
    assert executed == ["current"]


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_protocol_repair_cannot_enable_an_unlisted_tool(method):
    agent, llm, executed = build([response('get_balance("A")'), response(calls=[call(name="send_transaction")]), response("must not run")])
    assert invoke(agent, method)[0] == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 2 and not executed
    assert len(agent.last_tool_results) == 1
    assert "未找到" in agent.last_tool_results[0]["result"]


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("name", ["", "   ", None, "unregistered_tool"])
def test_invalid_tool_names_get_one_repair_without_registry_dispatch(method, name):
    agent, llm, executed = build([response(calls=[call(name=name)]), response(calls=[call(name=name)]), response("never")], required=False)
    events = []
    result, streamed = invoke(agent, method, on_event=events.append)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 2 and not executed
    assert len(agent.last_tool_results) == 2
    assert all("未执行" in row["result"] for row in agent.last_tool_results)
    assert events[-1]["type"] == "run_failed"
    assert [event["status"] for event in events if event["type"] == "tool_completed"] == ["denied", "denied"]
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_invalid_name_repair_can_use_original_readonly_tool_budget(method):
    agent, llm, executed = build([response(calls=[call(name="")]), response(calls=[call()]), response("核实结果")])
    assert invoke(agent, method)[0] == "核实结果"
    assert executed == ["current"] and len(llm.calls) == 3
    assert agent.last_protocol_error is None
    assert "未执行" in agent.last_tool_results[0]["result"]


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_repair_never_enables_even_registered_fund_operations(method):
    agent, llm, executed = build([response(calls=[call(name="")]), response(calls=[call(name="send_transaction")])], required=False)
    sent = []
    agent.tool_registry.register_function("send_transaction", "must not be reached", lambda value: sent.append(value))
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert not sent and not executed and len(llm.calls) == 2
    assert "send_transaction" not in {row["function"]["name"] for row in llm.calls[1][1]["tools"]}
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("recovered", [False, True])
def test_blank_final_response_is_repaired_once_or_fails_nonempty(method, recovered):
    final = "可以继续只读核验。" if recovered else " \n\t"
    agent, llm, executed = build([response(""), response(final), response("never")], required=False)
    result, streamed = invoke(agent, method)
    assert result == (final if recovered else TOOL_PROTOCOL_RECOVERY_REPLY)
    assert len(llm.calls) == 2 and not executed
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_empty_answer_after_real_tool_cannot_hide_behind_previous_transition(method):
    agent, llm, executed = build([response("正在查", calls=[call()]), response(""), response(" ")], required=False)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 3 and executed == ["current"]
    assert llm.calls[-1][1]["tool_choice"] == "none"
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_no_tools_blank_reply_is_bounded_and_nonempty(method):
    class PlainLLM:
        calls = 0
        def invoke_message(self, *_args, **_kwargs):
            self.calls += 1
            return response("  ")
        def invoke_message_stream(self, *args, **kwargs):
            kwargs["on_content"]("  ")
            return self.invoke_message(*args, **kwargs)
    llm = PlainLLM()
    agent = ToolUseAgent(llm)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY and llm.calls == 2
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("bad_final", ["blank", "tool_call"])
def test_forced_final_protocol_failure_is_recorded_and_repaired_once(method, bad_final):
    bad = response(" ") if bad_final == "blank" else response("must not show", calls=[call(name="")])
    agent, llm, executed = build([response(calls=[call()]), bad, bad], turns=1)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 3 and executed == ["current"]
    assert [kwargs["tool_choice"] for _, kwargs in llm.calls] == ["none", "none", "none"]
    assert len(agent.last_tool_results) == (3 if bad_final == "tool_call" else 1)
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_mixed_invalid_batch_never_partially_dispatches(method):
    agent, llm, executed = build([response(calls=[call(), call(name="")]), response("不能获取有效数据。")], required=False)
    result, streamed = invoke(agent, method)
    assert result == "不能获取有效数据。"
    assert not executed and len(agent.last_tool_results) == 2
    assert all(getattr(row["result"], "status") == "denied" for row in agent.last_tool_results)
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_cancellation_after_invalid_call_suppresses_repair(method):
    cancelled = threading.Event()
    agent, llm, executed = build([response(calls=[call(name="")]), response("never")], required=False)
    llm.on_reply = cancelled.set
    result, streamed = invoke(agent, method, cancel_check=cancelled.is_set)
    assert result == streamed == "" and len(llm.calls) == 1
    assert not executed and not agent.last_tool_results


@pytest.mark.parametrize("marker", [
    "<tool_call>", "</tool_call>", "<tool_calls>", "</tool_calls>",
    "<|tool_call|>", "<|tool_calls|>", "<function=get_balance>",
    "<tool_cal", "<|tool_ca", " \n```xml\n<tool_call>\n```",
    '<tool_call>{"name":"get_balance","arguments":{"input":"untrusted"}}</tool_call>',
])
@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_serialized_protocol_without_required_tools_gets_one_readonly_repair(method, marker):
    agent, llm, executed = build([
        response(marker), response(calls=[call()]), response("余额已核实为 1.250001 USDC。"),
    ], required=False)
    llm.chunk_size = 1
    result, streamed = invoke(agent, method)
    assert result == "余额已核实为 1.250001 USDC。"
    assert len(llm.calls) == 3 and executed == ["current"]
    assert agent.last_protocol_error is None
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_repeated_protocol_marker_is_failed_not_a_successful_final_answer(method):
    agent, llm, executed = build([
        response("<tool_call>"), response("<tool_call>"), response("must not reach"),
    ], required=False)
    llm.chunk_size = 1
    events = []
    result, streamed = invoke(agent, method, on_event=events.append)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 2 and not executed and not agent.last_tool_results
    assert agent.last_protocol_error == "TOOL_EVIDENCE_UNAVAILABLE"
    assert events[-1]["type"] == "run_failed"
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("marker", ["<tool_call>", "<tool_cal", "```xml\n<tool_call>\n```"])
@pytest.mark.parametrize("recovered", [False, True])
def test_no_tools_protocol_fragments_are_held_and_repaired_once(method, marker, recovered):
    final = "目前没有可用查询工具，无法核实实时持仓。"
    llm = PlainQueueLLM([response(marker), response(final if recovered else marker), response("never")])
    llm.chunk_size = 1
    agent = ToolUseAgent(llm)
    result, streamed = invoke(agent, method)
    assert result == (final if recovered else TOOL_PROTOCOL_RECOVERY_REPLY)
    assert len(llm.calls) == 2 and not agent.last_tool_results
    assert agent.last_protocol_error == (None if recovered else "TOOL_EVIDENCE_UNAVAILABLE")
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("budget", [0, 1])
@pytest.mark.parametrize("recovered", [False, True])
def test_protocol_marker_repair_cannot_exceed_exhausted_tool_budget(method, budget, recovered):
    final = "已有资料不足，无法继续核实。"
    replies = [response(calls=[call()])] if budget else []
    replies += [response("<tool_call>"), response(final if recovered else "<tool_call>"), response("never")]
    agent, llm, executed = build(replies, required=False, budget=budget)
    llm.chunk_size = 1
    result, streamed = invoke(agent, method)
    assert result == (final if recovered else TOOL_PROTOCOL_RECOVERY_REPLY)
    assert len(llm.calls) == budget + 2
    assert executed == (["current"] if budget else [])
    assert llm.calls[-1][1]["tool_choice"] == "none"
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_forced_final_protocol_marker_is_corrected_without_more_tools(method):
    agent, llm, executed = build([
        response(calls=[call()]), response("<tool_call>"), response("已完成只读查询。"),
    ], turns=1)
    result, streamed = invoke(agent, method)
    assert result == "已完成只读查询。"
    assert len(llm.calls) == 3 and executed == ["current"]
    assert [kwargs["tool_choice"] for _, kwargs in llm.calls] == ["none", "none", "none"]
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("has_tools", [False, True])
@pytest.mark.parametrize("text", [
    "不要把 <tool_call> 文本当作已经完成的工具调用。",
    "工具调用标记示例是 `<tool_call>`，它不是查询结果。",
    "<table>是 HTML 的表格标签。",
])
def test_protocol_marker_mentions_in_explanations_remain_valid(method, has_tools, text):
    if has_tools:
        agent, llm, executed = build([response(text)], required=False)
    else:
        llm = PlainQueueLLM([response(text)])
        agent = ToolUseAgent(llm)
        executed = []
    llm.chunk_size = 1
    result, streamed = invoke(agent, method)
    assert result == text and len(llm.calls) == 1 and not executed
    assert not is_tool_protocol_artifact(text)
    if method == "run_stream":
        assert streamed == text


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_marker_repair_cannot_convert_serialized_text_into_fund_operation(method):
    marker = '<tool_call>{"name":"send_transaction","arguments":{"input":"never"}}</tool_call>'
    agent, llm, executed = build([response(marker), response(calls=[call(name="send_transaction")])], required=False)
    sent = []
    agent.tool_registry.register_function("send_transaction", "must not run", sent.append)
    result, streamed = invoke(agent, method)
    assert result == TOOL_PROTOCOL_RECOVERY_REPLY
    assert len(llm.calls) == 2 and not sent and not executed
    assert "send_transaction" not in {tool["function"]["name"] for tool in llm.calls[1][1]["tools"]}
    if method == "run_stream":
        assert streamed == result


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("has_tools", [False, True])
def test_cancellation_after_protocol_marker_never_releases_or_repairs_it(method, has_tools):
    cancelled = threading.Event()
    if has_tools:
        agent, llm, executed = build([response("<tool_call>"), response("never")], required=False)
    else:
        llm = PlainQueueLLM([response("<tool_call>"), response("never")])
        agent = ToolUseAgent(llm)
        executed = []
    llm.chunk_size = 1
    llm.on_reply = cancelled.set
    result, streamed = invoke(agent, method, cancel_check=cancelled.is_set)
    assert result == streamed == ""
    assert len(llm.calls) == 1 and not executed and not agent.last_tool_results


def _assert_valid_turn_structure(messages):
    for index, msg in enumerate(messages):
        if msg.get("role") == "assistant" and not msg.get("tool_calls"):
            assert str(msg.get("content") or "").strip(), f"empty assistant turn at {index}"
        if index > 0:
            assert not (
                messages[index - 1].get("role") == "user" and msg.get("role") == "user"
            ), f"consecutive user turns at {index - 1}->{index}"


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_repair_turns_never_emit_empty_assistant_or_consecutive_users(method):
    # Blank reply immediately after user message merges correction into user turn.
    agent, llm, _ = build([response(""), response("最终核实结果。")], required=False)
    assert invoke(agent, method)[0] == "最终核实结果。"
    _assert_valid_turn_structure(llm.calls[1][0])

    # Invalid tool call immediately after user message avoids consecutive user turns.
    agent2, llm2, _ = build([response(calls=[call(name="")]), response("无法执行。")], required=False)
    assert invoke(agent2, method)[0] == "无法执行。"
    _assert_valid_turn_structure(llm2.calls[1][0])

    # Blank final reply after a tool message inserts a non-empty assistant turn before correction.
    agent3, llm3, _ = build(
        [response("", calls=[call()]), response(""), response("已核对工具结果。")],
        required=False,
    )
    assert invoke(agent3, method)[0] == "已核对工具结果。"
    _assert_valid_turn_structure(llm3.calls[2][0])
