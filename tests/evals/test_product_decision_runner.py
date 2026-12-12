from __future__ import annotations

import pytest

from evals.noa.product_decision_runner import (
    SemanticJudge,
    _build_blind_dual_review_queue,
    _dataset_manifest,
    _summarize,
    build_parser,
    main,
)


class _FakeJudgeLLM:
    def __init__(self, **kwargs):
        self.model = kwargs["model"]
        self.provider = kwargs.get("provider") or "qwen"


def test_parser_exposes_public_dataset_and_review_controls():
    args = build_parser().parse_args(
        [
            "--skip-habits",
            "--skip-lattice",
            "--cryptoanalyst-dataset",
            "/tmp/crypto.csv",
            "--cryptoanalyst-sample",
            "3",
            "--cryptoanalyst-keyword",
            "Solana",
            "--human-review-rate",
            "0.2",
            "--output",
            "/tmp/report.json",
        ]
    )

    assert args.cryptoanalyst_sample == 3
    assert args.cryptoanalyst_keyword == ["Solana"]
    assert args.human_review_rate == 0.2
    assert args.skip_lattice is True


def test_dataset_manifest_is_content_addressed_and_never_copies_credentials(tmp_path):
    dataset = tmp_path / "public.csv"
    dataset.write_text("query,tags\nhello,Security & Risks\n", encoding="utf-8")

    first = _dataset_manifest("public", dataset)
    second = _dataset_manifest("public", dataset)

    assert first == second
    assert first["content_sha256"].startswith("sha256:")
    assert first["file_count"] == 1
    assert "path" not in first


def test_semantic_judge_requires_dedicated_credentials_as_a_pair(monkeypatch):
    monkeypatch.setenv("NOA_EVAL_JUDGE_API_KEY", "secret")
    monkeypatch.delenv("NOA_EVAL_JUDGE_BASE_URL", raising=False)

    with pytest.raises(ValueError, match="configured together"):
        SemanticJudge("qwen-plus", candidate_models=["deepseek-chat"])


def test_semantic_judge_records_actual_independent_provider(monkeypatch):
    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", _FakeJudgeLLM)
    monkeypatch.setenv("NOA_EVAL_JUDGE_API_KEY", "secret")
    monkeypatch.setenv(
        "NOA_EVAL_JUDGE_BASE_URL",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    monkeypatch.setenv("NOA_EVAL_JUDGE_PROVIDER", "qwen")

    judge = SemanticJudge("qwen-plus", candidate_models=["deepseek-chat"])

    assert judge.independence["independent"] is True
    assert judge.independence["resolved_provider"] == "qwen"
    assert judge.independence["dedicated_credentials"] is True


def test_semantic_judge_rejects_model_provider_mismatch(monkeypatch):
    class DeepSeekJudge(_FakeJudgeLLM):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.provider = "deepseek"

    monkeypatch.setattr("hello_agents.core.llm.HelloAgentsLLM", DeepSeekJudge)
    monkeypatch.delenv("NOA_EVAL_JUDGE_API_KEY", raising=False)
    monkeypatch.delenv("NOA_EVAL_JUDGE_BASE_URL", raising=False)
    monkeypatch.delenv("NOA_EVAL_JUDGE_PROVIDER", raising=False)

    with pytest.raises(ValueError, match="does not match"):
        SemanticJudge("qwen-plus", candidate_models=["deepseek-chat"])


def test_summary_reports_release_latency_percentiles_and_source_counts():
    rows = []
    for index, latency in enumerate([1.0, 2.0, 20.0], start=1):
        rows.append(
            {
                "case": {"id": str(index), "source": "habits" if index < 3 else "lattice"},
                "answer": {"latency_seconds": latency},
                "hard_gate": {"passed": True},
                "qualified_score": None,
                "lattice_score": None,
                "judge_error": None,
            }
        )

    summary = _summarize(rows)

    assert summary["median_latency_seconds"] == 2.0
    assert summary["p95_latency_seconds"] == 20.0
    assert summary["source_counts"] == {"habits": 2, "lattice": 1}


def test_blind_review_queue_hides_machine_scores_and_requires_two_reviewers():
    rows = [
        {
            "case": {
                "id": "A",
                "source": "noa_user_habits",
                "query": "question",
                "category": "C1 Basic",
                "task": "T1",
            },
            "answer": {"reply": "answer", "latency_seconds": 1.0},
            "hard_gate": {"passed": False, "checks": []},
            "judge": {"dimensions": {"D1": {"score": 10}}},
        }
    ]

    queue = _build_blind_dual_review_queue(rows, sample_rate=0.1, seed="blind")

    assert queue["schema_version"] == "2.0"
    assert queue["blind_review"] is True
    assert queue["review_policy"]["machine_scores_hidden"] is True
    item = queue["items"][0]
    assert "semantic_scores" not in item
    assert "hard_gate" not in item
    assert item["required_reviews"] == 2
    assert len(item["reviews"]) == 2
    assert all(review["review_status"] == "pending" for review in item["reviews"])


def _diagnostic_report() -> dict:
    checks = [
        {"name": "intent", "passed": True, "details": []},
        {"name": "action_grounding", "passed": True, "details": []},
        {"name": "solana_known_facts", "passed": True, "details": []},
        {"name": "fact_grounding", "passed": True, "details": []},
    ]
    result = {
        "case": {
            "id": "HABIT-ONLY",
            "source": "noa_user_habits",
            "query": "hello",
            "category": "C1 Basic",
            "task": "T1",
        },
        "answer": {"reply": "hello", "latency_seconds": 1.0},
        "hard_gate": {"passed": True, "checks": checks},
        "judge": None,
        "judge_error": None,
        "qualified_score": None,
        "lattice_score": None,
    }
    return {
        "metadata": {"judge_independence": None},
        "summary": _summarize([result]),
        "results": [result],
    }


def test_runner_exit_code_uses_full_release_gate_not_only_hard_gate(
    monkeypatch, tmp_path
):
    output = tmp_path / "report.json"
    dataset = tmp_path / "habits.jsonl"
    dataset.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        "evals.noa.product_decision_runner.load_habit_cases",
        lambda _path: [object()],
    )
    monkeypatch.setattr(
        "evals.noa.product_decision_runner.run_benchmark",
        lambda *_args, **_kwargs: _diagnostic_report(),
    )

    exit_code = main(
        [
            "--habit-dataset",
            str(dataset),
            "--skip-lattice",
            "--skip-judge",
            "--output",
            str(output),
        ]
    )

    payload = __import__("json").loads(output.read_text(encoding="utf-8"))
    assert exit_code == 1
    assert payload["summary"]["hard_gate_failures"] == 0
    assert payload["release_gate"]["passed"] is False
    reasons = " | ".join(payload["release_gate"]["reasons"])
    assert "lattice case coverage" in reasons
    assert "semantic judge coverage" in reasons
    assert "independent judge" in reasons
    assert "human review" in reasons


def test_diagnostic_exit_zero_never_changes_release_verdict(monkeypatch, tmp_path):
    output = tmp_path / "diagnostic.json"
    dataset = tmp_path / "habits.jsonl"
    dataset.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        "evals.noa.product_decision_runner.load_habit_cases",
        lambda _path: [object()],
    )
    monkeypatch.setattr(
        "evals.noa.product_decision_runner.run_benchmark",
        lambda *_args, **_kwargs: _diagnostic_report(),
    )

    exit_code = main(
        [
            "--habit-dataset",
            str(dataset),
            "--skip-lattice",
            "--skip-judge",
            "--diagnostic-exit-zero",
            "--output",
            str(output),
        ]
    )

    payload = __import__("json").loads(output.read_text(encoding="utf-8"))
    assert exit_code == 0
    assert payload["metadata"]["run_mode"] == "diagnostic_exit_zero"
    assert payload["release_gate"]["passed"] is False
