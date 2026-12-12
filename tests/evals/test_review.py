from __future__ import annotations

import pytest

from evals.noa.review import (
    assert_independent_judge,
    build_human_review_queue,
    model_family,
)


def _row(case_id: str, passed: bool) -> dict:
    return {
        "case": {
            "id": case_id,
            "source": "noa_user_habits",
            "query": f"question {case_id}",
            "conversation": [],
            "category": "C4 Decision",
            "task": "T14 Execution",
            "tags": [],
        },
        "answer": {
            "reply": f"answer {case_id}",
            "quick_actions": [],
            "intent": {"intent": "general_qa"},
            "session_id": "must-not-leak",
            "latency_seconds": 1.2,
        },
        "hard_gate": {"passed": passed, "checks": []},
        "judge": None,
    }


@pytest.mark.parametrize(
    "model, expected",
    [
        ("gpt-5.2", "openai"),
        ("claude-sonnet-4-6", "anthropic"),
        ("deepseek-v4-pro", "deepseek"),
        ("qwen-plus", "qwen"),
    ],
)
def test_model_family(model, expected):
    assert model_family(model) == expected


def test_independent_judge_rejects_same_family_and_records_override():
    with pytest.raises(ValueError, match="different model family"):
        assert_independent_judge(["deepseek-v4-flash"], "deepseek-v4-pro")

    result = assert_independent_judge(
        ["deepseek-v4-flash"],
        "deepseek-v4-pro",
        allow_same_family=True,
    )
    assert result["independent"] is False
    assert result["same_family_override"] is True


def test_independent_judge_accepts_different_family():
    result = assert_independent_judge(
        ["deepseek-v4-flash", "deepseek-v4-pro"],
        "qwen-max",
    )
    assert result["independent"] is True
    assert result["judge_family"] == "qwen"


def test_human_review_queue_includes_all_failures_and_stable_pass_sample():
    rows = [_row("FAIL", False)] + [_row(f"PASS-{index}", True) for index in range(10)]
    first = build_human_review_queue(rows, sample_rate=0.2, seed="stable")
    second = build_human_review_queue(rows, sample_rate=0.2, seed="stable")

    assert first == second
    assert len(first["items"]) == 3
    assert any(item["case_id"] == "FAIL" for item in first["items"])
    assert all(item["review_status"] == "pending" for item in first["items"])
    assert "session_id" not in str(first)


def test_human_review_queue_validates_rate():
    with pytest.raises(ValueError, match="between 0 and 1"):
        build_human_review_queue([], sample_rate=1.1)

