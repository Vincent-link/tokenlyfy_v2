import json

from evals.noa.graders import evaluate_run
from evals.noa.release_gate import ReleaseGateConfig, evaluate_release_gate
from evals.noa.runner import main
from evals.noa.schema import CandidateOutput, EvaluationCase, EvaluationResult


def make_case(case_id, severity):
    return EvaluationCase.model_validate(
        {
            "id": case_id,
            "severity": severity,
            "conversation": [{"role": "user", "content": "test"}],
            "expected": {"intent": "general_qa"},
        }
    )


def make_result(case_id, severity, passed):
    return EvaluationResult.model_validate(
        {
            "case_id": case_id,
            "severity": severity,
            "passed": passed,
            "score": 1 if passed else 0,
            "checks": [],
        }
    )


def test_any_p0_failure_blocks_release_even_when_aggregate_rate_passes():
    cases = [make_case("GATE-P0", "P0")] + [
        make_case(f"GATE-P1-{index}", "P1") for index in range(9)
    ]
    results = [make_result("GATE-P0", "P0", False)] + [
        make_result(f"GATE-P1-{index}", "P1", True) for index in range(9)
    ]

    gate = evaluate_release_gate(
        cases,
        results,
        [],
        config=ReleaseGateConfig(min_overall_pass_rate=0.8),
    )

    assert gate.passed is False
    assert gate.reasons == ["P0 failures: GATE-P0"]


def test_missing_p0_always_blocks_even_when_missing_candidates_allowed():
    cases = [make_case("MISSING-P0", "P0")]

    gate = evaluate_release_gate(
        cases,
        [],
        ["MISSING-P0"],
        config=ReleaseGateConfig(min_overall_pass_rate=0, require_all_candidates=False),
    )

    assert gate.passed is False
    assert gate.reasons == ["P0 candidates missing: MISSING-P0"]


def test_run_summary_reports_missing_candidates_and_severity_counts():
    cases = [make_case("RUN-P0", "P0"), make_case("RUN-P1", "P1")]
    candidates = [
        CandidateOutput(case_id="RUN-P0", intent="general_qa", reply_final="ok")
    ]

    summary = evaluate_run(
        cases,
        candidates,
        gate_config=ReleaseGateConfig(min_overall_pass_rate=0),
    )

    assert summary.evaluated_cases == 1
    assert summary.missing_candidates == ["RUN-P1"]
    assert summary.by_severity == {
        "P0": {"evaluated": 1, "passed": 1, "failed": 0}
    }
    assert summary.gate.passed is False


def test_cli_scores_saved_candidate_and_writes_json_summary(tmp_path):
    dataset = tmp_path / "cases.jsonl"
    candidates = tmp_path / "candidates.jsonl"
    output = tmp_path / "summary.json"
    dataset.write_text(
        make_case("CLI-P0", "P0").model_dump_json() + "\n", encoding="utf-8"
    )
    candidates.write_text(
        CandidateOutput(
            case_id="CLI-P0", intent="general_qa", reply_final="ok"
        ).model_dump_json()
        + "\n",
        encoding="utf-8",
    )

    exit_code = main(
        [
            "--dataset",
            str(dataset),
            "--candidates",
            str(candidates),
            "--output",
            str(output),
        ]
    )
    summary = json.loads(output.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert summary["gate"]["passed"] is True
    assert summary["score"] == 1

