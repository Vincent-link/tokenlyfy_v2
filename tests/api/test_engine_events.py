import json

from hello_agents.api.engine_events import PublicEngineTrace


RUN_ID = "a" * 32


def event(kind, sequence, **kwargs):
    return {"type": kind, "run_id": RUN_ID, "sequence": sequence, **kwargs}


def test_trace_strips_private_data_and_hashes_call_identity():
    trace = PublicEngineTrace()
    trace.record(event("run_started", 1, reasoning="private", arguments={"key": "secret"}))
    trace.record(event("tool_started", 2, tool_name="get_balance", call_id="secret-provider-id"))
    trace.record(event("tool_completed", 3, tool_name="get_balance", call_id="secret-provider-id",
                       status="timeout", elapsed_ms=1250, result="wallet secret"))
    trace.record(event("run_completed", 4))
    assert "secret" not in json.dumps(trace.events)
    assert "private" not in json.dumps(trace.events)
    assert trace.events[1]["call_id"] == trace.events[2]["call_id"]
    assert trace.summary_lines() == ["钱包余额工具 · 查询超时（1.2 秒）"]
    assert trace.merge_steps(["会话上下文", "钱包余额工具 · 读取数据", "结果校验"]) == [
        "会话上下文", "钱包余额工具 · 查询超时（1.2 秒）", "结果校验",
    ]
    assert trace.record(event("tool_completed", 5, status="success")) is None


def test_trace_ignores_invalid_duplicate_and_cross_run_events():
    trace = PublicEngineTrace()
    assert trace.record({"type": []}) is None
    assert trace.record(event("run_started", True)) is None
    assert trace.record(event("run_started", 1))
    assert trace.record(event("run_started", 1)) is None
    assert trace.record({**event("run_started", 2), "run_id": "b" * 32}) is None
    assert trace.record(event("tool_completed", 2, call_id="c", status="invented")) is None
    assert trace.record(event("tool_completed", 2, call_id="c", tool_name="private token",
                              status="denied", elapsed_ms=float("inf")))
    assert trace.events[-1]["tool_name"] == "unknown"
    assert "elapsed_ms" not in trace.events[-1]


def test_trace_is_bounded_but_keeps_terminal_and_legacy_steps():
    trace = PublicEngineTrace(limit=2)
    trace.record(event("run_started", 1))
    trace.record(event("tool_started", 2, call_id="c", tool_name="get_balance"))
    assert trace.record(event("tool_started", 3, call_id="d", tool_name="get_balance")) is None
    trace.record(event("run_failed", 4))
    assert len(trace.events) == 2
    assert trace.events[-1]["type"] == "run_failed"
    assert PublicEngineTrace().merge_steps(["旧版查询记录"]) == ["旧版查询记录"]


def test_invalid_elapsed_cannot_discard_terminal_outcome():
    for elapsed in (10 ** 400, -(10 ** 400), float('nan'), float('inf'), True, 'secret'):
        trace = PublicEngineTrace()
        recorded = trace.record(event('run_completed', 1, elapsed_ms=elapsed))
        assert recorded == event('run_completed', 1)
        assert trace.events[-1]['type'] == 'run_completed'
