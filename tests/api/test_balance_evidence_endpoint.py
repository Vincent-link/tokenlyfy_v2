"""Real agent evidence must reach monetary postprocessing without re-encoding."""
import hello_agents.trading as _noa_trading

import json

import pytest
from fastapi.testclient import TestClient

from evals.noa.live_adapter import FrozenToolRegistry
from evals.noa.schema import ToolFixture
from hello_agents.agents.tool_use_agent import TOOL_PROTOCOL_RECOVERY_REPLY
from hello_agents.trading import create_trading_assistant
from hello_agents.trading.intent import IntentResult, safe_intent_semantics
from hello_agents.trading.tools import ChainBalanceTool
from hello_agents.wallet import AggregatedBalance, ChainBalance, ChainId, Connection, NativeBalance, TokenBalance
from tests.agents.test_tool_protocol_recovery import QueueLLM, call, response
from tests.api.test_chat_runtime_guards import _configured_app, _login


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("balance_state", ["complete", "failed", "partial"])
def test_real_agent_frozen_balance_reaches_endpoint_fee_policy(
    monkeypatch, tmp_path, stream, balance_state
):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k: IntentResult(
        "balance_query", "simple", False, 1.0, "frozen Flash balance semantics", "llm",
        semantics={
            **safe_intent_semantics(),
            "follow_up_topics": ["balance", "fees"],
            "focus_symbols": ["SOL", "USDC"],
        },
    ))
    monkeypatch.setattr(ChainBalanceTool, "run", lambda *_a, **_k: pytest.fail("must never call RPC-backed balance tool"))
    # No assistant.last_tool_results mock: actual native dispatch must collect
    # the same production-format string that the endpoint consumes.
    observed = {}

    def factory(**kwargs):
        bound = kwargs["bound_connections"]
        conn = Connection(chain_id=ChainId.SOLANA, address=bound[0]["address"])
        native = NativeBalance(symbol="SOL", amount_raw="210000", amount_human="0.00021", decimals=9)
        balance = ChainBalance(chain_id=conn.chain_id, address=conn.address, native=native, tokens=[
            TokenBalance(mint="synthetic-test-USDC", symbol="USDC", amount_raw="9123456", amount_human="9.123456", decimals=6),
        ])
        aggregate = AggregatedBalance(
            connections=[conn],
            by_chain={} if balance_state == "failed" else {f"solana:{conn.address}": balance},
            errors=[] if balance_state == "complete" else ["fixture RPC unavailable"],
        )
        frozen_summary = aggregate.to_summary()
        registry = FrozenToolRegistry({"get_balance": ToolFixture(result=frozen_summary, source="synthetic-production-summary")})
        llm = QueueLLM([
            response(calls=[call(arguments='{"connections":"model-must-not-select-a-wallet"}')]),
            response("需要补充总额 0.002112 SOL。这是故意错误的模型充值结论。"),
        ])
        assistant = create_trading_assistant(llm=llm, tool_registry=registry, max_turns=2, **kwargs)
        assistant._agent.tool_timeout_seconds = None
        observed.update(assistant=assistant, registry=registry, llm=llm, bound=bound, summary=frozen_summary)
        return assistant

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", factory)
    question = (
        "查一下当前余额。只按我提供的估计测算：本次基础费和优先费合计 0.000011 SOL，"
        "创建账户还需 0.002101 SOL；没有费用赞助。请算所需 SOL 总额和缺口，别开始交易。"
    )
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        reply = client.post("/trading/chat/stream" if stream else "/trading/chat", json={"user_id": uid, "message": question})
        assert reply.status_code == 200
        events = [json.loads(line) for line in reply.iter_lines() if line] if stream else []
        answer = events[-1]["response"] if stream else reply.json()
        assert answer["ok"]
        assert answer["swap_intent"] is None
        assert observed["assistant"].last_tool_results == [{"name": "get_balance", "result": observed["summary"]}]
        execution = observed["registry"].fixture_executions[0]
        assert json.loads(execution.arguments["connections"]) == observed["bound"]
        if balance_state == "complete":
            assert "本轮余额查询返回：0.00021 SOL" in answer["reply"]
            assert "USDC 可用余额：9.123456 USDC" in answer["reply"]
            assert "不是实时交易预检" in answer["reply"]
            assert "所需 SOL 总额：0.002112 SOL" in answer["reply"]
            assert "缺口：0.001902 SOL" in answer["reply"]
            assert "还需补充 0.001902 SOL" in answer["reply"]
            assert "故意错误" not in answer["reply"]
            # Deterministic post-tool short-circuit answers directly from verified
            # balance evidence without burning a redundant synthesis LLM call.
            assert len(observed["llm"].calls) == 1
            assert answer["stream_mode"] == "deterministic_shortcut"
        else:
            assert answer["reply"] == TOOL_PROTOCOL_RECOVERY_REPLY
            assert "0.002112" not in answer["reply"]
            assert len(observed["llm"].calls) == 1
        if stream:
            assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == answer["reply"]
        saved = client.get(f'/chat/sessions/{answer["session_id"]}', params={"user_id": uid}).json()
        assert saved["messages"][-1]["content"] == answer["reply"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("protocol", ["empty_tool_name", "empty_final_text", "tool_marker"])
def test_real_endpoint_never_persists_empty_protocol_success(monkeypatch, tmp_path, stream, protocol):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k: IntentResult(
        "token_detail", "complex", True, 1.0, "synthetic protocol test", "llm",
        semantics={**safe_intent_semantics(), "follow_up_topics": ["authority", "liquidity"]},
    ))
    observed = {}
    def factory(**kwargs):
        registry = FrozenToolRegistry({})
        bad = response(calls=[call(name="")]) if protocol == "empty_tool_name" else response(
            "<tool_call>" if protocol == "tool_marker" else " \n"
        )
        llm = QueueLLM([bad, bad, response("must not reach")])
        assistant = create_trading_assistant(llm=llm, tool_registry=registry, max_turns=4, **kwargs)
        observed.update(registry=registry, llm=llm, assistant=assistant)
        return assistant
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", factory)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response_obj = client.post("/trading/chat/stream" if stream else "/trading/chat", json={"user_id": uid, "message": "只读检查这个合成代币的风险，不下单。"})
        assert response_obj.status_code == 200
        events = [json.loads(line) for line in response_obj.iter_lines() if line] if stream else []
        answer = events[-1]["response"] if stream else response_obj.json()
        assert answer["reply"] == TOOL_PROTOCOL_RECOVERY_REPLY
        assert answer["quick_actions"] == [] and answer["swap_intent"] is None
        assert answer["reply_state"] == "recoverable_error"
        assert answer["error_code"] == "TOOL_EVIDENCE_UNAVAILABLE"
        assert answer["retryable"] is True
        assert observed["registry"].fixture_executions == []
        assert len(observed["llm"].calls) == 2
        assert observed["assistant"].last_protocol_error == "TOOL_EVIDENCE_UNAVAILABLE"
        assert answer["execution_events"][-1]["type"] == "run_failed"
        if stream:
            assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == answer["reply"]
        saved = client.get(f'/chat/sessions/{answer["session_id"]}', params={"user_id": uid}).json()
        assert saved["messages"][-1]["content"] == TOOL_PROTOCOL_RECOVERY_REPLY
        assert saved["messages"][-1]["meta"]["reply_state"] == "recoverable_error"
        assert saved["messages"][-1]["meta"]["retryable"] is True


@pytest.mark.parametrize("stream", [False, True])
def test_portfolio_flash_extra_topic_and_protocol_marker_recover_end_to_end(monkeypatch, tmp_path, stream):
    """Replay the screenshot failure through Flash validation and real dispatch."""
    from types import SimpleNamespace
    from hello_agents.trading import config

    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setenv("TRADING_INTENT_LLM", "1")
    flash_json = json.dumps({
        "intent": "portfolio_analysis", "complexity": "complex", "use_reasoning": True,
        "confidence": 0.95, "reason": "分析持仓与风险",
        "semantics": {**safe_intent_semantics(), "follow_up_topics": ["pnl", "concentration", "liquidity", "risk"]},
    })
    monkeypatch.setattr(config, "build_intent_llm", lambda: SimpleNamespace(invoke=lambda *_a, **_k: flash_json))
    monkeypatch.setattr(ChainBalanceTool, "run", lambda *_a, **_k: pytest.fail("must not query real wallet"))
    observed = {}
    final_text = "当前钱包有 1.25 SOL。历史成本未知，无法计算盈亏。"

    def factory(**kwargs):
        registry = FrozenToolRegistry({"get_balance": ToolFixture(result="current wallet balance: 1.25 SOL", source="synthetic")})
        llm = QueueLLM([response("<tool_call>"), response(calls=[call()]), response(final_text)])
        assistant = create_trading_assistant(llm=llm, tool_registry=registry, max_turns=3, **kwargs)
        assistant._agent.tool_timeout_seconds = None
        observed.update(registry=registry, llm=llm, assistant=assistant)
        return assistant

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", factory)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        result = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
            "user_id": uid, "message": "根据我当前连接的钱包，简要分析持仓与风险",
        })
        assert result.status_code == 200
        events = [json.loads(line) for line in result.iter_lines() if line] if stream else []
        answer = events[-1]["response"] if stream else result.json()
        assert answer["intent"]["source"] == "llm"
        assert answer["intent"]["intent"] == "portfolio_analysis"
        assert answer["intent"]["semantics"]["follow_up_topics"] == ["pnl", "concentration", "liquidity"]
        assert answer["reply"] == final_text
        assert answer["reply_state"] == "complete" and answer["error_code"] is None
        assert len(observed["registry"].fixture_executions) == 1
        assert len(observed["llm"].calls) == 3
        assert observed["assistant"].last_protocol_error is None
        assert answer["swap_intent"] is None
        if stream:
            assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == final_text
        saved = client.get(f'/chat/sessions/{answer["session_id"]}', params={"user_id": uid}).json()
        assert saved["messages"][-1]["content"] == final_text
