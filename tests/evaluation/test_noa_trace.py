import hashlib
import json
import time
from unittest.mock import MagicMock

import pytest

from hello_agents.agents.tool_use_agent import ToolUseAgent
from hello_agents.observability.noa_trace import (
    capture_noa_trace,
    get_active_noa_trace,
    redact_trace_value,
)
from hello_agents.tools.registry import ToolRegistry


def _tool_call(call_id: str, name: str, arguments: str):
    function = MagicMock(name="function")
    function.name = name
    function.arguments = arguments
    call = MagicMock(name="tool_call")
    call.id = call_id
    call.type = "function"
    call.function = function
    return call


def _response(*, content="", tool_calls=None):
    response = MagicMock()
    response.content = content
    response.reasoning_content = ""
    response.tool_calls = tool_calls or []
    return response


def test_capture_context_is_opt_in_nested_and_restored():
    assert get_active_noa_trace() is None
    with capture_noa_trace() as outer:
        assert get_active_noa_trace() is outer
        with capture_noa_trace() as inner:
            assert get_active_noa_trace() is inner
        assert get_active_noa_trace() is outer
    assert get_active_noa_trace() is None


def test_redaction_removes_nested_and_inline_credentials():
    secret_values = ["sk-live-123", "hunter2", "seed words", "cookie-value"]
    value = {
        "api_key": secret_values[0],
        "nested": {
            "password": secret_values[1],
            "note": "seed_phrase=seed words; Authorization: Bearer abc.def.ghi",
        },
        "cookie": secret_values[3],
        "safe": {"mint": "So11111111111111111111111111111111111111112", "amount": 2},
        "binary": b"private material",
    }

    sanitized = redact_trace_value(value)
    encoded = json.dumps(sanitized, ensure_ascii=False)

    for secret in secret_values:
        assert secret not in encoded
    assert "abc.def.ghi" not in encoded
    assert sanitized["api_key"] == "[REDACTED]"
    assert sanitized["safe"]["amount"] == 2
    assert sanitized["binary"] == "[BYTES:16]"
    assert redact_trace_value("a" * 64) == "[REDACTED]"
    assert redact_trace_value(list(range(64))) == "[REDACTED_POSSIBLE_SECRET_KEY]"


def test_public_asset_token_is_preserved_only_for_allowlisted_risk_tool():
    collector_cases = [
        ("inspect_solana_token_risk", "ZEC", "ZEC"),
        ("some_authenticated_tool", "ZEC", "[REDACTED]"),
        ("inspect_solana_token_risk", "a" * 64, "[REDACTED]"),
    ]

    for name, raw_token, expected_token in collector_cases:
        registry = MagicMock()
        registry.execute_tool_call.return_value = "ok"
        agent = ToolUseAgent(tool_registry=registry, llm=MagicMock())
        with capture_noa_trace() as trace:
            agent._execute_tool_call(
                name,
                {"token": raw_token, "api_key": "still-secret"},
                call_id=f"{name}-1",
            )

        event = trace.events[0]
        assert event.name == name
        assert event.arguments["token"] == expected_token
        assert event.arguments["api_key"] == "[REDACTED]"


def test_sync_agent_records_order_call_id_hash_latency_and_no_result_body():
    registry = ToolRegistry()
    registry.register_function("first_tool", "First", lambda value: f"first:{value}")
    registry.register_function("second_tool", "Second", lambda value: f"second:{value}")
    calls = [
        _tool_call("call-a", "first_tool", '{"input":"SOL","token":"do-not-log"}'),
        _tool_call("call-b", "second_tool", '{"input":"USDC"}'),
    ]
    llm = MagicMock()
    llm.invoke_with_tools = MagicMock(
        side_effect=[_response(tool_calls=calls), _response(content="done")]
    )

    with capture_noa_trace() as trace:
        output = ToolUseAgent(llm, registry).run([{"role": "user", "content": "go"}])

    assert output == "done"
    events = trace.to_dict()
    assert [(row["order"], row["call_id"], row["name"]) for row in events] == [
        (1, "call-a", "first_tool"),
        (2, "call-b", "second_tool"),
    ]
    assert events[0]["arguments"] == {"input": "SOL", "token": "[REDACTED]"}
    assert events[0]["status"] == "success"
    assert events[0]["result_sha256"] == hashlib.sha256(b"first:SOL").hexdigest()
    assert events[0]["latency_ms"] >= 0
    assert "first:SOL" not in json.dumps(events)


def test_stream_agent_uses_same_trace_hook():
    registry = ToolRegistry()
    registry.register_function("balance", "Balance", lambda value: f"balance:{value}")
    llm = MagicMock()
    llm.invoke_with_tools_stream = MagicMock(
        side_effect=[
            _response(
                tool_calls=[_tool_call("stream-1", "balance", '{"input":"SOL"}')]
            ),
            _response(content="10 SOL"),
        ]
    )
    tool_calls = []
    tool_results = []

    with capture_noa_trace() as trace:
        output = ToolUseAgent(llm, registry).run_stream(
            [{"role": "user", "content": "balance"}],
            on_tool_call=tool_calls.append,
            on_tool_result=lambda name, result: tool_results.append((name, result)),
        )

    assert output == "10 SOL"
    # Trace collection must not alter the public streaming callback contract.
    assert tool_calls == ["balance"]
    assert tool_results == [("balance", "balance:SOL")]
    assert len(trace.events) == 1
    assert trace.events[0].call_id == "stream-1"
    assert trace.events[0].name == "balance"
    assert trace.events[0].status == "success"


def test_timeout_and_declared_error_are_structured_without_raw_secret():
    registry = ToolRegistry()

    def slow(_value):
        time.sleep(0.1)
        return "late"

    registry.register_function("slow", "Slow", slow)
    agent = ToolUseAgent(
        tool_registry=registry, llm=MagicMock(), tool_timeout_seconds=0.01
    )

    with capture_noa_trace() as trace:
        result = agent._execute_tool_call(
            "slow", {"password": "never-store-me"}, call_id="timeout-1"
        )

    assert "超时" in result
    event = trace.events[0]
    assert event.status == "timeout"
    assert event.arguments["password"] == "[REDACTED]"
    assert event.result_sha256 == hashlib.sha256(result.encode()).hexdigest()
    assert "never-store-me" not in json.dumps(trace.to_dict(), ensure_ascii=False)


@pytest.mark.parametrize(
    ("result", "expected_status", "expected_error"),
    [
        ('{"ok":false,"error":"upstream unavailable"}', "error", "tool_returned_error"),
        ("Error: upstream unavailable", "error", "tool_returned_error"),
        ("request cancelled", "cancelled", "tool_cancelled"),
    ],
)
def test_returned_failures_are_classified_without_retaining_body(
    result, expected_status, expected_error
):
    registry = MagicMock()
    registry.execute_tool_call.return_value = result
    agent = ToolUseAgent(tool_registry=registry, llm=MagicMock())

    with capture_noa_trace() as trace:
        assert agent._execute_tool_call("status", {}, call_id="status-1") == result

    assert trace.events[0].status == expected_status
    assert trace.events[0].error == expected_error
    assert result not in json.dumps(trace.to_dict())


def test_raised_exception_is_traced_safely_and_behavior_is_unchanged():
    registry = MagicMock()
    registry.execute_tool_call.side_effect = RuntimeError("token=super-secret")
    agent = ToolUseAgent(tool_registry=registry, llm=MagicMock())

    with (
        capture_noa_trace() as trace,
        pytest.raises(RuntimeError, match="super-secret"),
    ):
        agent._execute_tool_call("boom", {"input": "x"}, call_id="error-1")

    event = trace.events[0]
    assert event.status == "error"
    assert event.result_sha256 is None
    assert event.error == "RuntimeError"
    assert "super-secret" not in json.dumps(trace.to_dict())


def test_default_path_does_not_construct_or_record_trace():
    registry = ToolRegistry()
    registry.register_function("ping", "Ping", lambda value: f"pong:{value}")
    agent = ToolUseAgent(tool_registry=registry, llm=MagicMock())

    assert get_active_noa_trace() is None
    assert (
        agent._execute_tool_call("ping", {"input": "ok"}, call_id="ignored")
        == "pong:ok"
    )
    assert get_active_noa_trace() is None
