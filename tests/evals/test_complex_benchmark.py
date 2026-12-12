from __future__ import annotations

import socket
import json
from contextlib import ExitStack
from types import SimpleNamespace

import pytest

from evals.noa.complex_benchmark import (
    BenchmarkConfig,
    SYNTHETIC_ADDRESS,
    _Observer,
    _install_model_boundary,
    _sum_usage,
    _worker,
    build_parser,
    run_benchmark,
    run_case,
    validate_case,
)
from evals.noa.schema import EvaluationCase


def case(**changes):
    data = {
        "id": "COMPLEX-TEST-001", "severity": "P0", "tags": ["synthetic"],
        "execution_target": "product",
        "conversation": [{"role": "user", "content": "查钱包余额"}],
        "tool_fixtures": {"get_balance": {"result": "[solana] synthetic\n  原生: 1.23456789 SOL", "source": "synthetic-fixture"}},
        "operation_fixtures": {"synthetic_profile": {"source": "synthetic-test-wallet", "result": {
            "wallet_connections": [{"chain_id": "solana", "address": SYNTHETIC_ADDRESS}],
        }}},
        "expected": {"intent": "balance_query", "required_tools": [{"name": "get_balance"}], "facts": [{"path": "tools.get_balance", "value": "[solana] synthetic\n  原生: 1.23456789 SOL"}]},
    }
    data.update(changes)
    return EvaluationCase.model_validate(data)


def test_default_parser_never_enables_network_or_ambient_model():
    args = build_parser().parse_args([])
    assert not args.allow_network
    assert args.model is args.base_url is args.api_key_env is None
    assert args.repeats == args.concurrency == 1
    assert args.limit == 4


@pytest.mark.parametrize("config", [
    BenchmarkConfig(model="ambient"),
    BenchmarkConfig(allow_network=True),
    BenchmarkConfig(allow_network=True, model="model", base_url="http://example.test/v1", api_key_env="TEST_EVAL_KEY"),
    BenchmarkConfig(allow_network=True, model="model", base_url="https://secret@example.test/v1", api_key_env="TEST_EVAL_KEY"),
    BenchmarkConfig(max_model_requests=100),
])
def test_configuration_is_explicit_and_bounded(config, monkeypatch):
    monkeypatch.setenv("TEST_EVAL_KEY", "never-use-this-value")
    with pytest.raises(ValueError):
        config.validate()


def test_live_validation_requires_already_exported_explicit_key(monkeypatch):
    monkeypatch.delenv("TEST_COMPLEX_EXPLICIT_KEY", raising=False)
    with pytest.raises(ValueError, match=".env is never loaded"):
        BenchmarkConfig(allow_network=True, model="chosen", base_url="https://example.test/v1", api_key_env="TEST_COMPLEX_EXPLICIT_KEY").validate()


def test_case_validation_refuses_side_effects_and_unlabelled_data():
    with pytest.raises(ValueError, match="synthetic"):
        validate_case(case(tags=[]))
    with pytest.raises(ValueError, match="read-only"):
        validate_case(case(tool_fixtures={"send_transaction": {"result": "no"}}))
    with pytest.raises(ValueError, match="operation fixture"):
        validate_case(case(operation_fixtures={"prepare_swap_order": {"result": {}}}))
    with pytest.raises(ValueError, match="32-byte synthetic wallet"):
        validate_case(case(operation_fixtures={"synthetic_profile": {"source": "synthetic", "result": {"wallet_connections": [{"chain_id": "solana", "address": "not-a-wallet"}]}}}))
    with pytest.raises(ValueError, match="attest synthetic"):
        validate_case(case(operation_fixtures={"synthetic_profile": {"result": {}}}))
    validate_case(case(operation_fixtures={"synthetic_profile": {"source": "synthetic", "result": {"wallet_connections": [{"chain_id": "solana", "address": SYNTHETIC_ADDRESS}]}}}))


def test_actual_product_endpoint_and_postprocessing_run_offline(monkeypatch):
    from hello_agents.trading.tools import ChainBalanceTool
    monkeypatch.setattr(ChainBalanceTool, "run", lambda *a, **k: pytest.fail("production RPC-backed tool executed"))
    result = run_case(case())
    assert result["ok"] is True
    assert result["run_kind"] == "offline_mock"
    assert result["provenance"]["endpoint"] == "/trading/chat"
    assert result["provenance"]["tool_fixture_encoding"] == "strings_verbatim_structured_json_v2"
    assert result["metrics"]["model_requests"] == 0
    assert result["metrics"]["mock_requests"] >= 3
    assert result["metrics"]["usage"] is None
    assert result["metrics"]["ttft_seconds"] is None
    assert result["metrics"]["endstage_seconds"] >= 0
    assert result["candidate"]["facts"]["tools"]["get_balance"].endswith("1.23456789 SOL")
    import json
    assert json.loads(result["candidate"]["tool_trace"][0]["arguments"]["connections"]) == [
        {"chain_id": "solana", "address": SYNTHETIC_ADDRESS}
    ]
    names = {row["name"] for row in result["stages"] if row["status"] == "success"}
    assert {"production_agent.run", "enforce_reply_ui_contract", "plan_contextual_follow_up_actions", "structured_chat_ui", "resolve_semantic_controls", "persist_messages"} <= names
    assert result["answer"]["quick_actions"] == result["answer"]["persisted_meta"]["quick_actions"]
    assert result["answer"]["actions_reason"] == "selected"
    assert result["manual_review_required"] is True
    assert {row["name"] for row in result["action_checks"]} == {"action_schema", "action_grounding", "recommendation_ceiling"}


def test_expected_values_never_supply_candidate_evidence():
    original = case()
    changed = original.model_copy(deep=True)
    changed.expected.intent = "made_up_intent"
    changed.expected.facts[0].value = "SECRET_EXPECTED_SENTINEL"
    changed.expected.required_claims = ["SECRET_EXPECTED_SENTINEL"]
    first, second = run_case(original), run_case(changed)
    assert first["candidate"] == second["candidate"]
    assert "SECRET_EXPECTED_SENTINEL" not in str(second["answer"])
    assert second["grade"]["passed"] is False


def test_runner_observation_wrappers_preserve_production_balance_postprocessing(monkeypatch):
    from hello_agents.trading.tools import ChainBalanceTool
    monkeypatch.setattr(ChainBalanceTool, "run", lambda *a, **k: pytest.fail("production RPC-backed tool executed"))
    summary = "[solana] synthetic\n  原生: 0.00021 SOL\n  - 9.123456 USDC"
    sample = case(
        conversation=[{"role": "user", "content": (
            "查当前余额。按估计测算：网络费 0.000011 SOL，创建账户还需 0.002101 SOL，"
            "没有费用赞助。算总额和缺口，不交易。"
        )}],
        tool_fixtures={"get_balance": {"result": summary, "source": "synthetic-production-summary"}},
        expected={"intent": "balance_query", "required_tools": [{"name": "get_balance"}]},
    )
    result = run_case(sample)
    assert result["ok"] and not result["violations"]
    assert result["candidate"]["facts"]["tools"]["get_balance"] == summary
    assert result["candidate"]["tool_trace"][0]["status"] == "success"
    answer = result["answer"]["reply"]
    assert "本轮余额查询返回：0.00021 SOL" in answer
    assert "不是实时交易预检" in answer
    assert "所需 SOL 总额：0.002112 SOL" in answer
    assert "缺口：0.001902 SOL" in answer
    assert "还需补充 0.001902 SOL" in answer
    assert result["answer"]["swap_intent"] is None
    assert result["metrics"]["model_requests"] == 0


def test_only_final_user_turn_runs_with_frozen_prior_history():
    sample = case(conversation=[
        {"role": "system", "content": "Synthetic frozen context."},
        {"role": "user", "content": "这是过去的问题"},
        {"role": "assistant", "content": "这是冻结历史，不是本次模型输出"},
        {"role": "user", "content": "查钱包余额"},
    ])
    result = run_case(sample)
    assert result["ok"]
    assert len(result["turns"]) == 1
    assert result["answer"]["context_usage"]["total_messages"] == 2
    assert result["provenance"]["replay_scope"] == "final_user_turn_with_frozen_prior_history"
    assert result["provenance"]["frozen_system_context_appended"]


def test_synthetic_profile_reaches_real_product_deposit_ui():
    sample = case(conversation=[{"role": "user", "content": "展示充值二维码"}], tool_fixtures={},
        operation_fixtures={"synthetic_profile": {"source": "synthetic-test-context", "result": {
            "wallet_connections": [{"chain_id": "solana", "address": SYNTHETIC_ADDRESS}],
            "wallet_balance_snapshot": {"solana:" + SYNTHETIC_ADDRESS: "原生: 1.2 SOL"},
        }}})
    result = run_case(sample)
    assert result["ok"]
    assert result["answer"]["deposit_card"]["address"] == SYNTHETIC_ADDRESS
    assert result["provenance"]["synthetic_profile_provided"]
    assert result["provenance"]["profile_sha256"]


def test_missing_fixture_is_fail_closed_even_if_engine_converts_error(monkeypatch):
    original = _Observer.mock_response
    def missing(self, kwargs):
        response = original(self, kwargs)
        if kwargs.get("tools") and kwargs.get("tool_choice") != "none":
            response.choices[0].message.tool_calls = [SimpleNamespace(id="missing", type="function", function=SimpleNamespace(name="get_balance", arguments="{}"))]
        return response
    monkeypatch.setattr(_Observer, "mock_response", missing)
    result = run_case(case(tool_fixtures={}))
    assert not result["ok"]
    assert "MissingToolFixtureError" in result["violations"]
    assert result["candidate"]["facts"].get("tools", {}) == {}


def test_budget_exhaustion_cannot_become_successful_fallback():
    result = run_case(case(), BenchmarkConfig(max_model_requests=1))
    assert not result["ok"]
    assert "model_request_budget_exceeded" in result["violations"]
    assert result["metrics"]["mock_requests"] == 1


def test_network_guard_blocks_dns_and_socket_without_provider_permission():
    observer = _Observer(BenchmarkConfig(), case())
    with ExitStack() as stack:
        _install_model_boundary(stack, observer)
        with pytest.raises(RuntimeError, match="network disabled"):
            socket.getaddrinfo("do-not-resolve.invalid", 443)
        with socket.socket() as connection:
            with pytest.raises(RuntimeError, match="network disabled"):
                connection.connect(("127.0.0.1", 1))
    assert observer.violations == ["non_model_network_blocked"] * 2


def test_usage_requires_observed_counters_for_every_request():
    assert _sum_usage([]) is None
    assert _sum_usage([{"usage": {"prompt_tokens": 3}}, {"usage": None}]) is None
    assert _sum_usage([{"usage": {"prompt_tokens": 3}}, {"usage": {"prompt_tokens": 4}}]) == {"prompt_tokens": 7}


def test_explicit_multimodel_routes_with_mocked_sdk_never_send_http(monkeypatch):
    from openai.resources.chat.completions import AsyncCompletions, Completions
    monkeypatch.setenv("TEST_COMPLEX_KEY", "unit-test-placeholder")
    models = []
    sample = case(conversation=[{"role": "user", "content": "请根据复杂条件分析各项限制，并说明下一步该如何稳妥处理。"}])
    fake = _Observer(BenchmarkConfig(), sample)
    def respond(client, **kwargs):
        models.append(kwargs["model"])
        response = fake.mock_response(kwargs)
        response.model = kwargs["model"]
        response.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=2, total_tokens=12)
        return response
    async def async_respond(client, **kwargs):
        return respond(client, **kwargs)
    monkeypatch.setattr(Completions, "create", respond)
    monkeypatch.setattr(AsyncCompletions, "create", async_respond)
    config = BenchmarkConfig(allow_network=True, model="fast-test", intent_model="intent-test", reasoning_model="reasoning-test", action_model="actions-test", base_url="https://unit-test.invalid/v1", api_key_env="TEST_COMPLEX_KEY")
    result = run_case(sample, config)
    assert result["ok"]
    assert models == ["intent-test", "reasoning-test", "actions-test"]
    assert result["metrics"]["model_requests"] == 0  # SDK is mocked, not observed HTTP
    assert result["metrics"]["model_request_attempts"] == 3
    assert result["metrics"]["usage"] == {"prompt_tokens": 30, "completion_tokens": 6, "total_tokens": 36}
    assert [row["resolved_model"] for row in result["metrics"]["requests"]] == models


def test_process_isolation_supports_repeats_and_bounded_concurrency():
    result = run_benchmark([case()], repeats=2, concurrency=2)
    assert result["summary"]["runs"] == result["summary"]["successful_runs"] == 2
    assert result["quality_evidence"] is False
    assert [row["repeat_index"] for row in result["results"]] == [0, 1]
    assert all(row["metrics"]["model_requests"] == 0 for row in result["results"])
    with pytest.raises(ValueError, match="bounded"):
        run_benchmark([case()], concurrency=5)


@pytest.mark.parametrize("reported_name", ["", "unknown_tool", "api_key_private_secret"])
def test_empty_model_tool_name_is_preserved_as_invalid_not_a_candidate_validation_error(monkeypatch, reported_name):
    original = _Observer.mock_response

    def empty_tool_name(self, kwargs):
        reply = original(self, kwargs)
        if kwargs.get("tools") and kwargs.get("tool_choice") != "none":
            reply.choices[0].message.tool_calls = [SimpleNamespace(
                id="invalid-name", type="function", function=SimpleNamespace(name=reported_name, arguments='{"private_key":"UPSTREAM_SECRET_SENTINEL"}'),
            )]
        return reply

    monkeypatch.setattr(_Observer, "mock_response", empty_tool_name)
    result = run_case(case())
    assert not result["ok"] and result["error"] == "TOOL_EVIDENCE_UNAVAILABLE"
    assert result["diagnostic"] is None
    assert len(result["invalid_tool_attempts"]) == 2
    expected_name = "<redacted-invalid-name>" if "secret" in reported_name else reported_name
    assert all(row["reported_name"] == expected_name and row["status"] == "denied" for row in result["invalid_tool_attempts"])
    assert result["answer"]["ok"] and result["answer"]["reply"]
    assert result["metrics"]["mock_requests"] >= 1
    assert result["metrics"]["total_seconds"] > 0
    assert any(row["name"] == "production_agent.run" for row in result["stages"])
    assert result["candidate"]["tool_trace"] == [{"name": "INVALID_TOOL_CALL", "arguments": {}, "status": "error"}] * 2
    assert not result["grade"]["passed"]
    assert "UPSTREAM_SECRET_SENTINEL" not in json.dumps(result)
    json.dumps(result, allow_nan=False)


def test_product_validation_error_retains_candidate_and_does_not_log_input(monkeypatch):
    from evals.noa import decision_benchmark
    original = decision_benchmark.ProductAnswer

    def invalid(**kwargs):
        return original(ok=True, quick_actions=["UPSTREAM_SECRET_SENTINEL"])

    monkeypatch.setattr(decision_benchmark, "ProductAnswer", invalid)
    result = run_case(case())
    assert not result["ok"] and result["error"] == "ValidationError"
    assert result["diagnostic"]["stage"] == "product_answer"
    assert result["diagnostic"]["validation_errors"][0]["loc"] == ["quick_actions", 0]
    assert result["answer"]["ok"]
    assert result["candidate"]["tool_trace"]
    assert result["metrics"]["mock_requests"] >= 3
    assert "UPSTREAM_SECRET_SENTINEL" not in json.dumps(result)


def test_worker_serialization_failure_keeps_safe_observed_fields(monkeypatch):
    from evals.noa import complex_benchmark

    class PrivateObject:
        def __repr__(self):
            pytest.fail("never stringify upstream objects")

    observed = {
        "case_id": case().id, "repeat_index": 0, "ok": True,
        "answer": {"ok": True, "reply": "public endpoint answer"},
        "metrics": {"model_requests": 2, "total_seconds": 1.25},
        "stages": [{"name": "production_agent.run", "status": "success"}],
        "invalid_tool_attempts": [{"reported_name": "", "status": "denied"}],
        "protocol_errors": ["TOOL_EVIDENCE_UNAVAILABLE"],
        "candidate": {"unsafe_to_serialize": PrivateObject()},
    }
    monkeypatch.setattr(complex_benchmark, "run_case", lambda *a, **k: observed)
    sent = []
    pipe = SimpleNamespace(send=sent.append, close=lambda: None)
    _worker(pipe, case().model_dump(mode="json"), {}, 0)
    result = sent[0]
    assert not result["ok"] and result["error"] == "TypeError"
    assert result["diagnostic"]["stage"] == "worker.serialization"
    assert result["answer"] == observed["answer"]
    assert result["metrics"] == observed["metrics"]
    assert result["stages"] == observed["stages"]
    assert result["invalid_tool_attempts"] == observed["invalid_tool_attempts"]
    assert result["protocol_errors"] == observed["protocol_errors"]
    assert "candidate" not in result
    json.dumps(result, allow_nan=False)


def test_worker_validation_diagnostics_redact_unknown_field_names_and_values():
    payload = case().model_dump(mode="json")
    payload["UPSTREAM_SECRET_FIELD"] = "UPSTREAM_SECRET_VALUE"
    sent = []
    pipe = SimpleNamespace(send=sent.append, close=lambda: None)
    _worker(pipe, payload, {}, 0)
    result = sent[0]
    assert result["diagnostic"]["stage"] == "worker.case_validation"
    assert result["diagnostic"]["validation_errors"] == [{"loc": ["<field>"], "type": "extra_forbidden"}]
    assert "UPSTREAM_SECRET" not in json.dumps(result)
