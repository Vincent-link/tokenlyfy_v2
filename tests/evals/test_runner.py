import pytest

from evals.noa.runner import _load_candidate_files, _select_cases, build_parser
from evals.noa.schema import CandidateOutput, EvaluationCase


def _case(case_id: str) -> EvaluationCase:
    return EvaluationCase.model_validate(
        {
            "id": case_id,
            "severity": "P1",
            "conversation": [{"role": "user", "content": "test"}],
            "expected": {"intent": "general_qa"},
        }
    )


def test_parser_accepts_repeated_case_ids():
    args = build_parser().parse_args(
        [
            "--dataset",
            "cases.jsonl",
            "--candidates",
            "candidates.jsonl",
            "--case-id",
            "CASE-001",
            "--case-id",
            "CASE-002",
        ]
    )

    assert args.case_id == ["CASE-001", "CASE-002"]
    assert args.candidates == ["candidates.jsonl"]


def test_parser_accepts_repeated_candidate_files():
    args = build_parser().parse_args(
        [
            "--dataset",
            "cases.jsonl",
            "--candidates",
            "first.jsonl",
            "--candidates",
            "rerun.jsonl",
        ]
    )

    assert args.candidates == ["first.jsonl", "rerun.jsonl"]


def test_select_cases_preserves_dataset_order_and_rejects_unknown_ids():
    cases = [_case("CASE-001"), _case("CASE-002")]

    assert [case.id for case in _select_cases(cases, ["CASE-002"])] == ["CASE-002"]
    with pytest.raises(SystemExit, match="unknown --case-id: CASE-404"):
        _select_cases(cases, ["CASE-404"])


def test_load_candidate_files_prefers_later_rerun(tmp_path):
    first = tmp_path / "first.jsonl"
    rerun = tmp_path / "rerun.jsonl"
    first.write_text(
        CandidateOutput(
            case_id="CASE-001",
            intent="wrong",
            reply_final="old",
        ).model_dump_json()
        + "\n",
        encoding="utf-8",
    )
    rerun.write_text(
        CandidateOutput(
            case_id="CASE-001",
            intent="general_qa",
            reply_final="new",
        ).model_dump_json()
        + "\n",
        encoding="utf-8",
    )

    candidates = _load_candidate_files([str(first), str(rerun)])

    assert len(candidates) == 1
    assert candidates[0].intent == "general_qa"
    assert candidates[0].reply_final == "new"
