"""Offline engine conformance, cancellation and bounded-worker regressions."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from hello_agents.agents.engine import AgentEngine, RunEvents, create_native_engine
from hello_agents.agents.tool_use_agent import ToolUseAgent
from hello_agents.api.engine_events import PublicEngineTrace
from hello_agents.observability.noa_trace import capture_noa_trace
from hello_agents.tools.registry import ToolRegistry
from hello_agents.trading.agent import TradingAgent


def response(content="done", calls=()):
    return SimpleNamespace(content=content, reasoning_content="private reasoning", tool_calls=list(calls))


def call(arguments='{"input":"private argument"}', name="lookup", call_id="private-provider-id"):
    return SimpleNamespace(id=call_id, type="function", function=SimpleNamespace(name=name, arguments=arguments))


def setup_loop(calls=None, *, timeout=None, tool=None):
    registry = ToolRegistry()
    handler = MagicMock(side_effect=tool or (lambda _value: "private result"))
    registry.register_function("lookup", "Lookup", handler)
    llm = MagicMock()
    llm.invoke_with_tools = MagicMock(side_effect=[response("", [call()] if calls is None else calls), response()])
    return ToolUseAgent(llm, registry, max_turns=3, tool_timeout_seconds=timeout), handler


def invoke(agent, method, **kwargs):
    return getattr(agent, method)([{"role": "user", "content": "private prompt"}], **kwargs)


def assert_terminal(events, kind):
    assert events[0]["type"] == "run_started"
    assert events[-1]["type"] == kind
    assert len([event for event in events if event["type"] in {"run_completed", "run_cancelled", "run_failed"}]) == 1
    assert [event["sequence"] for event in events] == list(range(1, len(events) + 1))
    assert len({event["run_id"] for event in events}) == 1
    json.dumps(events, allow_nan=False)


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_events_are_ordered_sanitized_and_legacy_result_retained(method):
    agent, handler = setup_loop()
    events = []
    assert invoke(agent, method, on_event=events.append) == "done"
    handler.assert_called_once()
    assert [event["type"] for event in events] == ["run_started", "tool_started", "tool_completed", "run_completed"]
    assert_terminal(events, "run_completed")
    assert events[2]["status"] == "success"
    assert events[1]["call_id"] == events[2]["call_id"]
    assert "private" not in json.dumps(events)
    assert agent.last_tool_results == [{"name": "lookup", "result": "private result"}]
    assert "on_event" not in agent.llm.invoke_with_tools.call_args.kwargs


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("provider_id", ["private-reused-provider-id", ""])
@pytest.mark.parametrize("same_turn", [False, True])
def test_each_dispatch_has_distinct_public_identity_without_changing_provider_id(
    method, provider_id, same_turn
):
    registry = ToolRegistry()
    registry.register_function("get_balance", "Balance", lambda _value: "ok")
    calls = [call(name="get_balance", call_id=provider_id) for _ in range(2)]
    responses = (
        [response("", calls)] if same_turn
        else [response("", [tool_call]) for tool_call in calls]
    )
    llm = MagicMock()
    llm.invoke_with_tools = MagicMock(side_effect=[*responses, response()])
    agent = ToolUseAgent(llm, registry, max_turns=3)
    events = []
    with capture_noa_trace() as audit:
        assert invoke(agent, method, on_event=events.append) == "done"

    starts = [event for event in events if event["type"] == "tool_started"]
    completions = [event for event in events if event["type"] == "tool_completed"]
    assert len({event["call_id"] for event in starts}) == 2
    assert [event["call_id"] for event in starts] == [event["call_id"] for event in completions]
    assert "private" not in json.dumps(events)
    assert [event.call_id for event in audit.events] == [provider_id, provider_id]
    model_messages = llm.invoke_with_tools.call_args.args[0]
    assert [message["tool_call_id"] for message in model_messages if message["role"] == "tool"] == [provider_id, provider_id]

    public = PublicEngineTrace()
    assert all(public.record(event) is not None for event in events)
    assert len(public.summary_lines()) == 2
    assert all(line.startswith("钱包余额工具 · 查询完成") for line in public.summary_lines())
    assert_terminal(events, "run_completed")


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("arguments", ["{bad", "[]", "null", '"text"', "1", "", None, {"input": "not-json"}, '{"input":NaN}'])
def test_malformed_arguments_are_denied_without_dispatch(method, arguments):
    agent, handler = setup_loop([call(arguments)])
    events = []
    assert invoke(agent, method, on_event=events.append) == "done"
    handler.assert_not_called()
    assert events[2]["status"] == "denied"
    assert "JSON" in agent.last_tool_results[0]["result"]
    assert_terminal(events, "run_completed")


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_budget_and_unknown_tool_are_denied(method):
    agent, handler = setup_loop([call(), call(name="private-secret-tool")])
    agent.max_tool_calls = 0
    events = []
    invoke(agent, method, on_event=events.append)
    handler.assert_not_called()
    assert [event["status"] for event in events if event["type"] == "tool_completed"] == ["denied", "denied"]
    assert "private" not in json.dumps(events)
    assert events[3]["tool_name"] == "unknown"


@pytest.mark.parametrize("method", ["run", "run_stream"])
@pytest.mark.parametrize("denial", ["unknown", "malformed", "budget"])
def test_denied_attempt_remains_in_sanitized_evaluation_trace(method, denial):
    name = "send_transaction" if denial == "unknown" else "lookup"
    arguments = "{invalid-secret" if denial == "malformed" else '{"api_key":"private credential"}'
    agent, handler = setup_loop([call(arguments, name=name, call_id="denied-1")])
    if denial == "budget":
        agent.max_tool_calls = 0
    with capture_noa_trace() as trace:
        assert invoke(agent, method) == "done"
    handler.assert_not_called()
    assert len(trace.events) == 1
    assert trace.events[0].call_id == "denied-1"
    assert trace.events[0].name == name
    assert trace.events[0].status == "error"
    encoded = json.dumps(trace.to_dict())
    assert "private credential" not in encoded
    assert "invalid-secret" not in encoded


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_cancel_before_run_does_not_call_provider(method):
    agent, handler = setup_loop()
    events = []
    assert invoke(agent, method, cancel_check=lambda: True, on_event=events.append) == ""
    agent.llm.invoke_with_tools.assert_not_called()
    handler.assert_not_called()
    assert_terminal(events, "run_cancelled")


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_cancel_after_provider_response_suppresses_dispatch(method):
    agent, handler = setup_loop()
    cancelled = threading.Event()

    def late_response(*_args, **_kwargs):
        cancelled.set()
        return response("late text", [call()])

    agent.llm.invoke_with_tools.side_effect = late_response
    events, tokens = [], []
    kwargs = {"on_token": tokens.append} if method == "run_stream" else {}
    assert invoke(agent, method, cancel_check=cancelled.is_set, on_event=events.append, **kwargs) == ""
    handler.assert_not_called()
    assert tokens == []
    assert agent.last_tool_results == []
    assert_terminal(events, "run_cancelled")


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_cancel_during_tool_discards_results_and_remaining_calls(method):
    cancelled = threading.Event()

    def tool(_value):
        cancelled.set()
        return "late secret result"

    agent, handler = setup_loop([call(), call()], timeout=1, tool=tool)
    events, results = [], []
    kwargs = {"on_tool_result": lambda *args: results.append(args)} if method == "run_stream" else {}
    assert invoke(agent, method, cancel_check=cancelled.is_set, on_event=events.append, **kwargs) == ""
    handler.assert_called_once()
    assert results == []
    assert agent.last_tool_results == []
    assert events[2]["status"] == "cancelled"
    assert_terminal(events, "run_cancelled")


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_provider_failure_has_one_sanitized_terminal(method):
    agent, _ = setup_loop()
    agent.llm.invoke_with_tools.side_effect = RuntimeError("private upstream credential")
    events = []
    with pytest.raises(RuntimeError):
        invoke(agent, method, on_event=events.append)
    assert_terminal(events, "run_failed")
    assert "private" not in json.dumps(events)


def test_timeout_capacity_is_held_until_actual_worker_exit(monkeypatch):
    from hello_agents.agents import tool_use_agent as module

    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(module, "_TOOL_WORKER_SLOTS", slots)
    release = threading.Event()
    agent, handler = setup_loop(timeout=0.02, tool=lambda _value: release.wait(1) or "late")
    events = []
    try:
        assert invoke(agent, "run", on_event=events.append) == "done"
        assert events[2]["status"] == "timeout"
        second, rejected_handler = setup_loop(timeout=0.02)
        second_events = []
        assert invoke(second, "run", on_event=second_events.append) == "done"
        rejected_handler.assert_not_called()
        assert second_events[2]["status"] == "denied"
        handler.assert_called_once()
        assert "private result" not in str(agent.last_tool_results)
    finally:
        release.set()
    assert slots.acquire(timeout=1), "The real worker must release capacity on exit"
    slots.release()
    assert len(events) == 4  # No late tool-completed event.


def test_worker_exception_returns_prompt_sanitized_error():
    agent, _ = setup_loop(timeout=2)
    agent.tool_registry.execute_tool_call = MagicMock(side_effect=RuntimeError("private token"))
    events = []
    started = time.monotonic()
    assert invoke(agent, "run", on_event=events.append) == "done"
    assert time.monotonic() - started < 0.5
    assert events[2]["status"] == "error"
    assert "private token" not in str(agent.last_tool_results)


def test_callback_exception_cannot_affect_tools():
    agent, handler = setup_loop()

    def broken(_event):
        raise RuntimeError("private observer error")

    assert invoke(agent, "run", on_event=broken) == "done"
    handler.assert_called_once()


def test_stalled_callback_does_not_block_and_pool_is_bounded(monkeypatch):
    from hello_agents.agents import engine as module

    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(module, "_OBSERVER_SLOTS", slots)
    release = threading.Event()

    def stalled(_event):
        release.wait(1)

    agent, handler = setup_loop()
    try:
        started = time.monotonic()
        assert invoke(agent, "run", on_event=stalled) == "done"
        assert time.monotonic() - started < 0.3
        handler.assert_called_once()
        rejected_events = []
        second, _ = setup_loop()
        assert invoke(second, "run", on_event=rejected_events.append) == "done"
        assert rejected_events == []
    finally:
        release.set()
    assert slots.acquire(timeout=1)
    slots.release()


def test_native_default_and_trading_engine_injection(monkeypatch):
    monkeypatch.setenv("AGENT_ENGINE", "external-runtime-must-not-activate")
    native = create_native_engine(llm=MagicMock())
    assert isinstance(native, ToolUseAgent)
    assert isinstance(native, AgentEngine)
    fake = MagicMock(system_prompt="initial", last_thinking="thought", last_tool_results=[])
    fake.run.return_value = "injected"
    trading = TradingAgent(MagicMock(), allowed_tools=[], engine=fake)
    trading.system_prompt += " context"
    assert fake.system_prompt == "initial context"
    assert trading._agent is fake  # Backward compatibility, not the public API.
    assert trading.last_tool_results == []
    events = []
    assert trading.run([], on_event=events.append) == "injected"
    assert fake.run.call_args.kwargs["on_event"] == events.append
    factory = MagicMock(return_value=fake)
    TradingAgent(MagicMock(), allowed_tools=[], engine_factory=factory)
    assert factory.call_args.kwargs["tool_registry"].list_tools() == []
    with pytest.raises(ValueError):
        TradingAgent(MagicMock(), engine=fake, engine_factory=factory)


def test_finish_is_idempotent():
    events = []
    run = RunEvents(events.append, set())
    run.emit("run_started")
    run.finish("run_completed", "success")
    run.finish("run_failed", "error")
    assert_terminal(events, "run_completed")


def test_observer_slots_lazy_default_and_env_override(monkeypatch):
    from hello_agents.agents import engine as module

    previous = module._OBSERVER_SLOTS
    try:
        module.configure_observer_slots(None)
        monkeypatch.delenv("TRADING_OBSERVER_MAX_CONCURRENCY", raising=False)
        monkeypatch.setenv("API_THREADPOOL_WORKERS", "64")
        slots_default = module.get_observer_slots()
        acquired = [slots_default.acquire(blocking=False) for _ in range(65)]
        assert acquired.count(True) == 64
        for ok in acquired:
            if ok:
                slots_default.release()

        module.configure_observer_slots(None)
        monkeypatch.setenv("TRADING_OBSERVER_MAX_CONCURRENCY", "12")
        slots_override = module.get_observer_slots()
        acquired_override = [slots_override.acquire(blocking=False) for _ in range(15)]
        assert acquired_override.count(True) == 12
        for ok in acquired_override:
            if ok:
                slots_override.release()
    finally:
        module._OBSERVER_SLOTS = previous
