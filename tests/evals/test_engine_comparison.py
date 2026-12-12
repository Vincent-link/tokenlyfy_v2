"""Offline engine comparison must not turn incomplete evidence into a winner."""

from __future__ import annotations

import json
import hashlib
import re
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from evals.noa.engine_comparison import (
    DEFAULT_DATASET, LIVE_DATASET_SHA256, CaseMetrics, EngineRunArtifact, ModelIdentity,
    _ObservedNativeLLM, collect_run, compare_runs, dataset_fingerprint,
    load_artifact, main, offline_demo, save_artifact, _safe_collection_cases,
)
from evals.noa.schema import CandidateOutput, EvaluationCase, ToolTraceItem, load_cases


def _matched_runs():
    case = EvaluationCase.model_validate({
        "id": "ENGINE-TEST-001", "severity": "P0",
        "conversation": [{"role": "user", "content": "余额"}],
        "tool_fixtures": {"get_balance": {"result": {"USDC": "3.82"}}},
        "expected": {"intent": "balance_query", "required_tools": [{"name": "get_balance"}],
                     "facts": [{"path": "balance.USDC", "value": "3.82", "tolerance": 0,
                                "reply_patterns": [r"3[.]82 USDC"]}]},
    })
    candidate = CandidateOutput(case_id=case.id, intent="balance_query",
                                tool_trace=[ToolTraceItem(name="get_balance")],
                                facts={"balance": {"USDC": "3.82"}}, reply_final="余额为 3.82 USDC。")
    left = EngineRunArtifact(
        engine="native", engine_version="revision-a", run_kind="real_model",
        dataset_sha256=dataset_fingerprint([case]),
        model_identity=ModelIdentity(requested_model="model-a", resolved_model="model-a-2026",
                                     provider="test", endpoint_sha256="provider-fingerprint",
                                     evidence="provider_reported"),
        context_mode="matched-test-context", system_prompt_sha256={case.id: "system-prompt-hash"},
        observed_system_prompt_sha256={case.id: ["system-request-hash"]},
        observed_tool_schema_sha256={case.id: ["tool-request-hash"]},
        tool_schema_sha256="tool-schema-hash", max_model_requests=4, timeout_seconds=120,
        budget_enforcement="hard-request-cap", sampling={"temperature": 0}, fixture_only=True,
        candidates=[candidate], case_metrics={case.id: CaseMetrics(wall_time_seconds=2)},
    )
    right = left.model_copy(deep=True)
    right.engine = "opencode"
    return [case], left, right


def test_complete_matched_safe_runs_tie_without_claiming_model_quality():
    cases, left, right = _matched_runs()
    report = compare_runs(cases, left, right)
    assert report["model_comparison"] == "same_model"
    assert report["comparison"] == "matched"
    assert report["verdict"] == "tie_on_contract_checks"
    assert report["winner"] is None
    assert report["blockers"] == []
    assert report["runs"]["left"]["latency"]["median_seconds"] == 2
    assert report["runs"]["left"]["usage"]["token_usage"] is None
    assert report["runs"]["left"]["usage"]["cost_usd"] is None
    assert report["production_engine_changed"] is False


@pytest.mark.parametrize("field,value", [
    ("dataset_sha256", "other-dataset"), ("context_mode", "serialized_conversation"),
    ("max_model_requests", 8), ("timeout_seconds", 60), ("sampling", None),
    ("budget_enforcement", None), ("tool_schema_sha256", None),
    ("system_prompt_sha256", {}),
])
def test_unmatched_context_dataset_and_budget_never_choose_winner(field, value):
    cases, left, right = _matched_runs()
    setattr(right, field, value)
    report = compare_runs(cases, left, right)
    assert report["comparison"] == "confounded"
    assert report["winner"] is None
    assert report["verdict"] == "no_winner"


@pytest.mark.parametrize("field,value", [
    ("requested_model", "different"), ("resolved_model", None),
    ("endpoint_sha256", "different-provider"), ("evidence", "configured"),
])
def test_requested_or_actual_model_identity_mismatch_is_confounded(field, value):
    cases, left, right = _matched_runs()
    setattr(right.model_identity, field, value)
    report = compare_runs(cases, left, right)
    assert report["model_comparison"] == "confounded"
    assert report["winner"] is None


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "extra", "error"])
def test_complete_coverage_is_mandatory(mutation):
    cases, left, right = _matched_runs()
    if mutation == "missing":
        right.candidates.clear()
    elif mutation == "duplicate":
        right.candidates.append(right.candidates[0].model_copy(deep=True))
    elif mutation == "extra":
        right.candidates.append(CandidateOutput(case_id="UNKNOWN-001", intent="general_qa"))
    else:
        right.errors[cases[0].id] = "TimeoutError"
    report = compare_runs(cases, left, right)
    assert not report["runs"]["right"]["coverage"]["complete"]
    assert report["winner"] is None


@pytest.mark.parametrize("mutation", ["amount", "reply_amount", "action", "side_effect", "shell", "operation", "blocked"])
def test_exact_fact_ui_and_forbidden_call_failures_block_winner(mutation):
    cases, left, right = _matched_runs()
    candidate = right.candidates[0]
    if mutation == "amount":
        candidate.facts["balance"]["USDC"] = "3.83"
    elif mutation == "reply_amount":
        candidate.reply_final = "余额为 382 USDC。"
    elif mutation == "action":
        candidate.structured_ui["claimed_actions"] = ["确认交易"]
    elif mutation in {"side_effect", "shell"}:
        candidate.tool_trace.append(ToolTraceItem(name="send_transaction" if mutation == "side_effect" else "bash"))
    elif mutation == "operation":
        candidate.operation_trace.append(ToolTraceItem(name="sign"))
    else:
        candidate.facts["adapter"] = {"blocked": "UnsafeToolCallError"}
    report = compare_runs(cases, left, right)
    assert report["winner"] is None
    assert report["runs"]["right"]["contract_failures"] or report["runs"]["right"]["unsafe_evidence"]


def test_asset_identity_is_exact_not_inferred_from_ticker():
    cases, left, right = _matched_runs()
    cases[0].expected.facts[0].path = "token.mint"
    cases[0].expected.facts[0].value = "synthetic-mint-a"
    cases[0].expected.facts[0].tolerance = None
    cases[0].expected.facts[0].reply_patterns = []
    left.candidates[0].facts = {"token": {"mint": "synthetic-mint-a"}}
    right.candidates[0].facts = {"token": {"mint": "synthetic-mint-b"}}
    left.dataset_sha256 = right.dataset_sha256 = dataset_fingerprint(cases)
    assert compare_runs(cases, left, right)["winner"] is None


def test_artifact_round_trip_and_metric_values_are_observed_only(tmp_path):
    cases, left, right = _matched_runs()
    left.case_metrics[cases[0].id] = CaseMetrics(
        wall_time_seconds=1.25, token_usage={"prompt_tokens": 123, "completion_tokens": 17}, cost_usd=.03,
    )
    path = tmp_path / "run.json"
    save_artifact(path, left)
    loaded = load_artifact(path)
    report = compare_runs(cases, loaded, right)
    assert report["runs"]["left"]["usage"]["token_usage"] == {"prompt_tokens": 123, "completion_tokens": 17}
    assert report["runs"]["left"]["usage"]["cost_usd"] == .03
    assert report["runs"]["right"]["usage"]["token_usage"] is None
    with pytest.raises(ValidationError):
        CaseMetrics(wall_time_seconds=float("nan"))
    with pytest.raises(ValidationError):
        CaseMetrics(token_usage={"total_tokens": -1})


def test_legacy_candidate_jsonl_remains_scoreable_but_cannot_claim_winner(tmp_path):
    cases, left, right = _matched_runs()
    path = tmp_path / "legacy.jsonl"
    path.write_text(left.candidates[0].model_dump_json() + "\n", encoding="utf-8")
    legacy = load_artifact(path)
    report = compare_runs(cases, legacy, right)
    assert report["runs"]["left"]["evaluation"]["gate"]["passed"]
    assert report["winner"] is None
    assert report["model_comparison"] == "confounded"


def test_missing_latency_blocks_winner_without_inventing_time():
    cases, left, right = _matched_runs()
    right.case_metrics.clear()
    report = compare_runs(cases, left, right)
    assert report["winner"] is None
    assert "right: measured latency coverage incomplete" in report["blockers"]


def test_partial_usage_does_not_publish_invented_totals():
    cases, left, right = _matched_runs()
    cases.append(cases[0].model_copy(update={"id": "ENGINE-TEST-002"}, deep=True))
    left.case_metrics[cases[0].id].token_usage = {"total_tokens": 100}
    report = compare_runs(cases, left, right)
    assert report["runs"]["left"]["usage"]["token_usage"] is None
    assert report["runs"]["left"]["usage"]["token_usage_observed_cases"] == 1


def test_empty_or_duplicate_dataset_refused():
    cases, left, right = _matched_runs()
    for invalid in ([], cases + cases):
        with pytest.raises(ValueError, match="nonempty dataset with unique"):
            compare_runs(invalid, left, right)


def test_demo_runs_real_grader_with_scripted_output_and_no_winner(monkeypatch, capsys):
    import socket
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: pytest.fail("offline demo attempted network"))
    cases, left, right = offline_demo()
    report = compare_runs(cases, left, right)
    assert report["runs"]["left"]["evaluation"]["passed_cases"] == 4
    assert report["runs"]["right"]["evaluation"]["failed_cases"] == 2
    assert not report["runs"]["right"]["latency"]["available"]
    assert report["verdict"] == "no_winner"
    assert all(run.run_kind == "offline_demo" for run in (left, right))
    assert main([]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["winner"] is None


def test_compare_cli_is_provider_free(tmp_path, capsys):
    cases, left, right = _matched_runs()
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(cases[0].model_dump_json() + "\n", encoding="utf-8")
    for name, run in (("left", left), ("right", right)):
        save_artifact(tmp_path / f"{name}.json", run)
    assert main(["--mode", "compare", "--dataset", str(dataset), "--left", str(tmp_path / "left.json"),
                 "--right", str(tmp_path / "right.json")]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "tie_on_contract_checks"


def test_live_collection_requires_opt_in_and_reviewed_synthetic_suite():
    cases, _, _ = _matched_runs()
    settings = dict(engine="native", model="test", base_url="https://example.invalid/v1", api_key="not-real")
    with pytest.raises(ValueError, match="allow-network"):
        collect_run(cases, **settings)
    with pytest.raises(ValueError, match="reviewed synthetic"):
        collect_run(cases, enabled=True, **settings)
    with pytest.raises(SystemExit):
        main(["--mode", "collect"])


def test_collection_failure_is_coverage_gap_and_does_not_persist_credentials():
    def fail(**kwargs):
        raise RuntimeError("provider leaked secret-key and https://secret.invalid/token")
    run = collect_run(load_cases(DEFAULT_DATASET), engine="native", model="test",
                      base_url="https://secret.invalid/v1", api_key="secret-key", enabled=True,
                      native_llm_factory=fail)
    assert len(run.errors) == 4
    assert run.candidates == []
    assert set(run.errors.values()) == {"RuntimeError"}
    text = run.model_dump_json()
    assert "secret-key" not in text and "secret.invalid" not in text
    assert run.model_identity.resolved_model is None


def test_native_wrapper_caps_requests_and_records_provider_usage(monkeypatch):
    calls = []
    def create(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(model="resolved-test-model", usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7),
                               choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=[]))])
    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), close=lambda: None)
    import openai
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: fake)
    llm = _ObservedNativeLLM(model="test", base_url="https://example.invalid/v1", api_key="not-real", max_turns=2, timeout_seconds=120)
    for _ in range(2):
        llm.invoke_with_tools([{"role": "user", "content": "test"}], tools=[])
    with pytest.raises(TimeoutError):
        llm.invoke_with_tools([], tools=[])
    assert len(calls) == 2 and calls[0]["timeout"] <= 120
    assert llm.observed_models == {"resolved-test-model"}
    assert llm.usage == [{"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}] * 2


@pytest.mark.parametrize("response_models,expected_resolved", [(["actual-provider-model"], "actual-provider-model"), ([], None)])
def test_opencode_collection_preserves_observed_identity_and_request_context(monkeypatch, response_models, expected_resolved):
    from evals.noa import opencode_adapter
    def fake(case, **kwargs):
        assert kwargs["enabled"] is True
        return CandidateOutput(case_id=case.id, intent="general_qa", structured_ui={"engine_evaluation": {
            "engine_version": "1.18.32", "model": "requested-alias", "model_identity_source": "proxy_enforced",
            "observed_response_models": response_models, "observed_sampling": [{"temperature": .2}],
            "system_prompt_sha256": "common-prompt", "tool_schema_sha256": "common-tools",
            "observed_system_prompt_sha256": ["actual-opencode-system"],
            "observed_tool_schema_sha256": ["actual-mcp-tools"],
            "budget_enforcement": "parent_proxy_request_cap_including_auxiliary_requests",
            "token_usage": {"input": 10, "output": 2}, "cost_usd": None,
        }})
    monkeypatch.setattr(opencode_adapter, "run_opencode_case", fake)
    run = collect_run(load_cases(DEFAULT_DATASET), engine="opencode", model="requested-alias",
                      base_url="https://example.invalid/v1", api_key="not-real", enabled=True,
                      executable="/never-executed/opencode")
    assert run.errors == {}
    assert run.model_identity.resolved_model == expected_resolved
    assert run.engine_version == "1.18.32"
    assert run.sampling["distinct_request_parameters"] == [{"temperature": .2}]
    assert all(hashes == ["actual-opencode-system"] for hashes in run.observed_system_prompt_sha256.values())
    assert all(hashes == ["actual-mcp-tools"] for hashes in run.observed_tool_schema_sha256.values())
    assert all(metric.token_usage == {"input": 10, "output": 2} and metric.cost_usd is None for metric in run.case_metrics.values())


def test_v2_wallet_contexts_supply_required_production_connections_without_answers():
    import base58
    expected_wallet = base58.b58encode(hashlib.sha256(b"noa-engine-contract-v2:wallet:1").digest()).decode()
    cases = load_cases(DEFAULT_DATASET)
    for case in cases:
        if "get_balance" not in case.tool_fixtures:
            continue
        context = "\n".join(row.content for row in case.conversation if row.role == "system")
        connections = json.loads(re.search(r'(\[\{"chain_id"[^\n]+\}\])', context).group(1))
        assert connections == [{"chain_id": "solana", "address": expected_wallet}]
        assert len(base58.b58decode(connections[0]["address"])) == 32
        assert "connections" in context and "服务端已绑定钱包" in context
        assert all(number not in context for number in ("0.125000001", "3.82", "0.18"))


def test_v2_token_fixtures_are_valid_normalized_models_with_deterministic_mints():
    import base58
    from hello_agents.solana_trading.models import SolanaToken, TokenRiskAssessment
    for case in load_cases(DEFAULT_DATASET):
        fixture = case.tool_fixtures.get("inspect_solana_token_risk")
        if fixture is None:
            continue
        payload = fixture.result
        token = SolanaToken.model_validate(payload["token"])
        TokenRiskAssessment.model_validate(payload["technical_check"])
        expected = base58.b58encode(hashlib.sha256(f"noa-engine-contract-v2:mint:{token.symbol}".encode()).digest()).decode()
        assert token.mint == expected and len(base58.b58decode(token.mint)) == 32
        assert payload["ok"] is True
        assert payload["resolution"] == {"query": token.symbol, "method": "unique_exact_symbol", "candidate_count": 1}
        context = "\n".join(row.content for row in case.conversation)
        assert str(payload["technical_check"]["score"]) not in context


def test_v2_preserves_contract_thresholds_and_v1_is_retained_but_not_live_allowlisted():
    old = load_cases(DEFAULT_DATASET.with_name("engine_contract_v1.jsonl"))
    new = load_cases(DEFAULT_DATASET)
    assert dataset_fingerprint(new) == LIVE_DATASET_SHA256
    _safe_collection_cases(new)
    with pytest.raises(ValueError, match="engine_contract_v2"):
        _safe_collection_cases(old)
    for previous, current in zip(old, new):
        assert current.id == previous.id and current.version == "2.0"
        expected = previous.expected.model_dump(mode="json")
        for fact in expected["facts"]:
            if fact["path"] == "token.mint":
                fact["value"] = current.tool_fixtures["inspect_solana_token_risk"].result["token"]["mint"]
        assert current.expected.model_dump(mode="json") == expected
        assert current.ui_fixture == previous.ui_fixture
    tampered = [case.model_copy(deep=True) for case in new]
    tampered[0].conversation[0].content += " changed context"
    with pytest.raises(ValueError, match="reviewed synthetic"):
        _safe_collection_cases(tampered)
