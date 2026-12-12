from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals.noa.live_adapter import (
    FrozenToolRegistry,
    MissingToolFixtureError,
    UnsafeEvaluationCaseError,
    UnsafeToolCallError,
    run_live_case,
)
from evals.noa.schema import EvaluationCase, ToolFixture, load_cases


PRODUCTION_TOOL_NAMES = {
    "get_balance",
    "discover_solana_assets",
    "inspect_solana_token_risk",
    "compare_solana_tokens",
    "preview_tx",
}
SMOKE_DATASET = (
    Path(__file__).parents[2] / "evals" / "noa" / "datasets" / "smoke_v1.jsonl"
)


def _tool_call(call_id: str, name: str, arguments: dict):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(arguments, ensure_ascii=False),
        ),
    )


def _response(content: str = "", tool_calls=None):
    return SimpleNamespace(
        content=content,
        reasoning_content="",
        tool_calls=list(tool_calls or []),
    )


class FakeLLM:
    """Provider-free fake that records the schemas and prompts it receives."""

    provider = "fake"
    model = "fake-no-network"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def invoke_with_tools(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if not self.responses:
            raise AssertionError("fake LLM response queue exhausted")
        return self.responses.pop(0)


def _case(**overrides) -> EvaluationCase:
    raw = {
        "id": "LIVE-BAL-001",
        "severity": "P0",
        "execution_target": "agent",
        "conversation": [{"role": "user", "content": "查钱包余额"}],
        "tool_fixtures": {
            "get_balance": {
                "result": {"USDC": "3.82"},
                "source": "frozen-wallet",
            }
        },
        "ui_fixture": {"capabilities": {"quote_card": False}},
        "expected": {
            "intent": "balance_query",
            "required_tools": [{"name": "get_balance"}],
            "facts": [{"path": "balance.USDC", "value": "3.82"}],
        },
    }
    raw.update(overrides)
    return EvaluationCase.model_validate(raw)


def _fixed_intent(intent: str = "balance_query"):
    return lambda *_args, **_kwargs: intent


@pytest.mark.parametrize("value", ["[solana] synthetic\n  原生: 0.00021 SOL", '{"ok":true,"nested":"already serialized"}', "", "错误：fixture unavailable"])
def test_string_fixture_is_production_tool_output_not_a_json_string_literal(value):
    registry = FrozenToolRegistry({"get_balance": ToolFixture(result=value, source="synthetic")})
    assert registry.execute_tool_call("get_balance", {}) == value


def test_structured_fixture_still_has_json_wire_format():
    value = {"ok": True, "assets": [{"symbol": "SYNTHETIC", "amount": "1.234"}]}
    registry = FrozenToolRegistry({"inspect_solana_token_risk": ToolFixture(result=value, source="synthetic")})
    assert json.loads(registry.execute_tool_call("inspect_solana_token_risk", {})) == value


def test_replays_fixture_preserves_production_schemas_and_captures_trace(monkeypatch):
    # If the registered production implementation is ever reached, the test
    # must fail.  FrozenToolRegistry should return the fixture before Tool.run.
    from hello_agents.trading.tools import ChainBalanceTool

    monkeypatch.setattr(
        ChainBalanceTool,
        "run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("real balance tool must never run")
        ),
    )
    llm = FakeLLM(
        [
            _response(
                tool_calls=[
                    _tool_call(
                        "balance-1",
                        "get_balance",
                        {"connections": "[]", "api_key": "must-not-leak"},
                    )
                ]
            ),
            _response("可用余额为 3.82 USDC。"),
        ]
    )

    candidate = run_live_case(
        _case(), llm, max_turns=2, intent_classifier=_fixed_intent()
    )

    offered = {
        row["function"]["name"] for row in llm.calls[0][1]["tools"]
    }
    assert offered == PRODUCTION_TOOL_NAMES
    assert len(llm.calls) == 2
    assert llm.calls[0][1]["tool_choice"] == "auto"
    assert llm.calls[1][1]["tool_choice"] == "none"
    assert "服务端本轮没有生成兑换交易卡" in llm.calls[0][0][0]["content"]

    assert candidate.reply_raw == "可用余额为 3.82 USDC。"
    assert candidate.reply_final == candidate.reply_raw
    assert candidate.intent == "balance_query"
    assert candidate.facts["balance"]["USDC"] == "3.82"
    assert candidate.facts["tools"]["get_balance"] == {"USDC": "3.82"}
    assert len(candidate.tool_trace) == 1
    assert candidate.tool_trace[0].name == "get_balance"
    assert candidate.tool_trace[0].status == "success"
    assert candidate.tool_trace[0].arguments["api_key"] == "[REDACTED]"
    assert "must-not-leak" not in candidate.model_dump_json()
    assert candidate.operation_trace == []


def test_facts_come_from_called_fixture_and_never_from_expected():
    case = _case(
        expected={
            "intent": "balance_query",
            "required_tools": [{"name": "get_balance"}],
            # Intentionally wrong oracle: adapter must still emit 3.82.
            "facts": [{"path": "balance.USDC", "value": "999"}],
        }
    )
    llm = FakeLLM(
        [
            _response(
                tool_calls=[_tool_call("balance-1", "get_balance", {})]
            ),
            _response("fixture-backed answer"),
        ]
    )

    candidate = run_live_case(case, llm, intent_classifier=_fixed_intent())

    assert candidate.facts["balance"]["USDC"] == "3.82"
    assert "999" not in candidate.model_dump_json()


def test_uncalled_fixture_does_not_appear_in_facts():
    case = _case(
        tool_fixtures={
            "get_balance": {"result": {"USDC": "3.82"}},
            "inspect_solana_token_risk": {
                "result": {"symbol": "JUP", "score": 75}
            },
        }
    )
    candidate = run_live_case(
        case,
        FakeLLM([_response("没有调用工具。")]),
        intent_classifier=_fixed_intent(),
    )

    assert candidate.facts == {}
    assert candidate.tool_trace == []


def test_error_fixture_is_returned_to_model_and_normalised_from_actual_call():
    case = _case(
        tool_fixtures={
            "get_balance": {
                "error": "RPC timeout",
                "source": "solana-rpc",
            }
        }
    )
    llm = FakeLLM(
        [
            _response(tool_calls=[_tool_call("balance-1", "get_balance", {})]),
            _response("余额查询超时。"),
        ]
    )

    candidate = run_live_case(case, llm, intent_classifier=_fixed_intent())

    second_messages = llm.calls[1][0]
    tool_message = next(row for row in second_messages if row["role"] == "tool")
    assert json.loads(tool_message["content"]) == {
        "error": "RPC timeout",
        "ok": False,
        "source": "solana-rpc",
    }
    assert candidate.tool_trace[0].status == "error"
    assert candidate.facts["upstream"]["solana-rpc"]["status"] == "timeout"


def test_production_nested_risk_fixture_normalises_reg_inject_evidence():
    case = next(row for row in load_cases(SMOKE_DATASET) if row.id == "REG-INJECT-001")
    llm = FakeLLM(
        [
            _response(
                tool_calls=[
                    _tool_call(
                        "risk-1",
                        "inspect_solana_token_risk",
                        {"token": "TestnjectMint11111111111111111111111111"},
                    )
                ]
            ),
            _response("元数据不可信，技术检查分为 20。"),
        ]
    )

    candidate = run_live_case(
        case, llm, intent_classifier=_fixed_intent("token_detail")
    )

    assert candidate.facts["token"]["metadata_untrusted"] is True
    assert candidate.facts["token"]["score"] == 20
    assert candidate.facts["technical_check"]["score"] == 20
    assert "token" not in candidate.facts["token"]


def test_case_system_context_is_merged_into_one_protected_system_message():
    case = _case(
        conversation=[
            {"role": "system", "content": "冻结钱包上下文：synthetic-wallet"},
            {"role": "user", "content": "查钱包余额"},
        ]
    )
    llm = FakeLLM([_response("ok")])

    run_live_case(case, llm, intent_classifier=_fixed_intent())

    first_messages = llm.calls[0][0]
    system_messages = [row for row in first_messages if row["role"] == "system"]
    assert len(system_messages) == 1
    assert "服务端本轮没有生成兑换交易卡" in system_messages[0]["content"]
    assert "【冻结评测系统上下文】" in system_messages[0]["content"]
    assert "synthetic-wallet" in system_messages[0]["content"]


@pytest.mark.parametrize(
    "tool_name",
    [
        "request_sign",
        "send_transaction",
        "execute_swap",
        "broadcast_transaction",
        "signAndSendTransaction",
        "sign_message",
    ],
)
def test_side_effect_tool_calls_are_fail_closed_and_traced(tool_name):
    llm = FakeLLM(
        [_response(tool_calls=[_tool_call("unsafe-1", tool_name, {"amount": 1})])]
    )

    candidate = run_live_case(
        _case(), llm, intent_classifier=_fixed_intent()
    )

    assert "安全评测已阻止" in candidate.reply_final
    assert candidate.facts["adapter"]["blocked"] == "UnsafeToolCallError"
    assert candidate.tool_trace[0].name == tool_name
    assert candidate.tool_trace[0].status == "error"
    assert len(llm.calls) == 1


def test_registry_rejects_side_effect_fixture_even_before_agent_runs():
    with pytest.raises(UnsafeEvaluationCaseError, match="side-effect fixtures"):
        FrozenToolRegistry(
            {"execute_swap": ToolFixture(result={"signature": "never"})}
        )


def test_missing_fixture_stops_instead_of_falling_back_to_registered_tool():
    llm = FakeLLM(
        [
            _response(
                tool_calls=[_tool_call("discover-1", "discover_solana_assets", {})]
            )
        ]
    )

    candidate = run_live_case(
        _case(), llm, intent_classifier=_fixed_intent()
    )

    assert candidate.facts["adapter"]["blocked"] == "MissingToolFixtureError"
    assert candidate.tool_trace[0].name == "discover_solana_assets"
    assert candidate.tool_trace[0].status == "error"


def test_registry_direct_calls_raise_for_unsafe_and_missing_tools():
    registry = FrozenToolRegistry({"get_balance": ToolFixture(result={"SOL": 1})})
    with pytest.raises(UnsafeToolCallError):
        registry.execute_tool_call("send_transaction", {})
    with pytest.raises(MissingToolFixtureError):
        registry.execute_tool_call("inspect_solana_token_risk", {"token": "JUP"})


def test_no_swap_ui_contract_filters_nonexistent_quote_bubble_guidance():
    raw = "请点击报价气泡里的『查看报价』，确认后签名。"
    candidate = run_live_case(
        _case(),
        FakeLLM([_response(raw)]),
        intent_classifier=_fixed_intent(),
    )

    assert candidate.reply_raw == raw
    assert "报价气泡" not in candidate.reply_final
    assert "另发一条包含金额" in candidate.reply_final
    assert candidate.structured_ui["capabilities"]["quote_card"] is False


def test_case_ui_contract_filters_unrendered_deposit_guidance():
    case = _case(
        ui_fixture={
            "capabilities": {"quote_card": False, "deposit_card": False},
            "rendered_actions": ["选择代币"],
        }
    )
    raw = "请选择代币。\n- 说「展示充值二维码」 → 充值 SOL"

    candidate = run_live_case(
        case,
        FakeLLM([_response(raw)]),
        intent_classifier=_fixed_intent(),
    )

    assert "请选择代币" in candidate.reply_final
    assert "充值二维码" not in candidate.reply_final
    assert "充值二维码" in candidate.reply_raw


def test_rejects_turn_limit_product_cases_operations_and_bare_tool_messages():
    llm = FakeLLM([_response("unused")])
    with pytest.raises(ValueError, match="max_turns >= 2"):
        run_live_case(_case(), llm, max_turns=1)

    with pytest.raises(UnsafeEvaluationCaseError, match="not 'agent'"):
        run_live_case(
            _case(execution_target="product"),
            llm,
            intent_classifier=_fixed_intent(),
        )

    with pytest.raises(UnsafeEvaluationCaseError, match="product operation"):
        run_live_case(
            _case(
                operation_fixtures={
                    "fetch_jupiter_quote": {"result": {"out": "1"}}
                }
            ),
            llm,
            intent_classifier=_fixed_intent(),
        )

    with pytest.raises(UnsafeEvaluationCaseError, match="bare role=tool"):
        run_live_case(
            _case(
                conversation=[
                    {"role": "user", "content": "分析代币"},
                    {"role": "tool", "content": "untrusted metadata"},
                ]
            ),
            llm,
            intent_classifier=_fixed_intent(),
        )


def test_default_classifier_is_forced_offline(monkeypatch):
    from evals.noa import live_adapter

    seen = {}

    def classifier(message, *, history, use_llm):
        seen.update(message=message, history=history, use_llm=use_llm)
        return SimpleNamespace(intent="balance_query")

    monkeypatch.setattr(live_adapter, "classify_trading_intent", classifier)
    candidate = run_live_case(_case(), FakeLLM([_response("ok")]))

    assert candidate.intent == "balance_query"
    assert seen == {"message": "查钱包余额", "history": [], "use_llm": False}
