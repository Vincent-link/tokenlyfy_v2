from __future__ import annotations

from evals.noa.decision_release_gate import (
    DecisionReleasePolicy,
    build_parser,
    evaluate_decision_release,
)


CATEGORIES = (
    "C1 Basic",
    "C2 Comparative",
    "C3 Constrained",
    "C4 Decision",
    "C5 Ambiguous",
)


def _result(
    case_id: str,
    *,
    source: str = "noa_user_habits",
    category: str = "C1 Basic",
    passed: bool = True,
    latency: float | None = 2.0,
    judged: bool = True,
):
    checks = [
        {"name": "intent", "passed": passed, "details": []},
        {"name": "action_grounding", "passed": passed, "details": []},
        {"name": "solana_known_facts", "passed": passed, "details": []},
        {"name": "fact_grounding", "passed": passed, "details": []},
    ]
    return {
        "case": {"id": case_id, "source": source, "category": category},
        "answer": {"latency_seconds": latency},
        "hard_gate": {"passed": passed, "checks": checks},
        "judge": {"dimensions": {}} if judged else None,
        "judge_error": None,
    }


def _release_results() -> list[dict]:
    rows = [
        _result(f"HABIT-{index:02d}", category=CATEGORIES[index % len(CATEGORIES)])
        for index in range(12)
    ]
    rows.extend(
        _result(
            f"LATTICE-{index:04d}",
            source="lattice",
            category=CATEGORIES[index % len(CATEGORIES)],
        )
        for index in range(100)
    )
    return rows


def _report(results, *, independent: bool = True):
    return {
        "metadata": {
            "judge_independence": {
                "independent": independent,
                "same_family_override": not independent,
                "candidate_families": ["qwen"],
                "judge_family": "openai" if independent else "qwen",
            },
            "benchmark_inputs": [
                {
                    "source": "habits",
                    "content_sha256": "sha256:habit",
                    "file_count": 1,
                },
                {
                    "source": "lattice",
                    "content_sha256": "sha256:lattice",
                    "file_count": 1,
                },
            ],
        },
        "results": results,
    }


def _completed_review(*case_ids: str):
    return {
        "schema_version": "2.0",
        "blind_review": True,
        "items": [
            {
                "case_id": case_id,
                "required_reviews": 2,
                "reviews": [
                    {
                        "reviewer_id": "reviewer-a",
                        "review_status": "completed",
                        "decision": "pass",
                    },
                    {
                        "reviewer_id": "reviewer-b",
                        "review_status": "completed",
                        "decision": "pass",
                    },
                ],
            }
            for case_id in case_ids
        ],
    }


def _relaxed_policy(**overrides):
    values = {
        "min_habit_cases": 0,
        "min_lattice_cases": 0,
        "required_categories": (),
        "require_dataset_manifests": False,
        "require_completed_human_review": False,
    }
    values.update(overrides)
    return DecisionReleasePolicy(**values)


def test_release_cli_defaults_are_strict_but_explicitly_configurable():
    defaults = build_parser().parse_args(
        ["--report", "report.json", "--human-review", "review.json"]
    )
    assert defaults.min_habit_cases == 12
    assert defaults.min_lattice_cases == 100
    assert defaults.min_reviewers_per_case == 2

    custom = build_parser().parse_args(
        [
            "--report",
            "report.json",
            "--human-review",
            "review.json",
            "--min-habit-cases",
            "20",
            "--min-lattice-cases",
            "200",
        ]
    )
    assert custom.min_habit_cases == 20
    assert custom.min_lattice_cases == 200


def test_release_passes_only_when_full_sources_categories_and_all_layers_pass():
    rows = _release_results()
    reviewed_ids = [row["case"]["id"] for row in rows[:12]]

    result = evaluate_decision_release(
        _report(rows),
        human_review=_completed_review(*reviewed_ids),
    )

    assert result["passed"] is True
    assert result["metrics"]["source_counts"] == {"habits": 12, "lattice": 100}
    assert result["metrics"]["human_review"]["completion_rate"] == 1.0


def test_small_sample_fails_closed_even_if_every_observed_case_passes():
    rows = [
        _result("HABIT-1", category="C1 Basic"),
        _result("LATTICE-1", source="lattice", category="C2 Comparative"),
    ]
    result = evaluate_decision_release(
        _report(rows),
        human_review=_completed_review("HABIT-1"),
    )

    assert result["passed"] is False
    reasons = " | ".join(result["reasons"])
    assert "habits case coverage 1 below 12" in reasons
    assert "lattice case coverage 1 below 100" in reasons
    assert "category coverage missing" in reasons


def test_each_required_source_must_cover_every_category():
    rows = _release_results()
    for row in rows:
        if row["case"]["source"] == "lattice" and row["case"]["category"] == "C5 Ambiguous":
            row["case"]["category"] = "C1 Basic"
    reviewed_ids = [row["case"]["id"] for row in rows[:12]]

    result = evaluate_decision_release(
        _report(rows),
        human_review=_completed_review(*reviewed_ids),
    )

    assert result["passed"] is False
    assert any("lattice category coverage missing: C5 Ambiguous" in reason for reason in result["reasons"])


def test_missing_content_addressed_manifest_blocks_release():
    rows = _release_results()
    report = _report(rows)
    report["metadata"]["benchmark_inputs"] = report["metadata"]["benchmark_inputs"][:1]

    result = evaluate_decision_release(
        report,
        human_review=_completed_review(*[row["case"]["id"] for row in rows[:12]]),
    )

    assert result["passed"] is False
    assert any("dataset manifest missing: lattice" in reason for reason in result["reasons"])


def test_hard_failure_and_latency_cannot_be_averaged_away():
    rows = [
        _result("FAIL", passed=False, latency=40),
        _result("SLOW", latency=35),
    ] + [_result(f"PASS-{index}") for index in range(18)]
    result = evaluate_decision_release(
        _report(rows),
        policy=_relaxed_policy(),
    )
    assert result["passed"] is False
    assert any("hard gate" in reason for reason in result["reasons"])
    assert any("p95 latency" in reason for reason in result["reasons"])


def test_missing_nan_or_negative_latency_fails_closed():
    for invalid in (None, float("nan"), -1):
        result = evaluate_decision_release(
            _report([_result("A", latency=invalid)]),
            policy=_relaxed_policy(),
        )
        assert result["passed"] is False
        assert any("latency" in reason for reason in result["reasons"])


def test_same_family_or_missing_judge_coverage_blocks_release():
    report = _report([_result("A", judged=False)], independent=False)
    result = evaluate_decision_release(
        report,
        policy=_relaxed_policy(
            require_semantic_judge=True,
            require_independent_judge=True,
        ),
    )
    assert result["passed"] is False
    assert any("independent judge" in reason for reason in result["reasons"])
    assert any("semantic judge coverage 0/1" in reason for reason in result["reasons"])


def test_missing_concept_fact_reference_blocks_release_at_one_hundred_percent():
    rows = [_result("CONCEPT")]
    rows[0]["hard_gate"]["checks"][-1]["passed"] = False
    result = evaluate_decision_release(
        _report(rows),
        policy=_relaxed_policy(),
    )
    assert result["passed"] is False
    assert any("fact-grounding pass rate 0.000 below 1.000" in reason for reason in result["reasons"])


def test_legacy_single_review_is_read_but_cannot_satisfy_dual_review_policy():
    rows = _release_results()
    legacy = {
        "items": [
            {
                "case_id": row["case"]["id"],
                "reviewer_id": "legacy-reviewer",
                "review_status": "completed",
                "decision": "pass",
            }
            for row in rows[:12]
        ]
    }

    result = evaluate_decision_release(_report(rows), human_review=legacy)

    assert result["passed"] is False
    assert result["metrics"]["human_review"]["pending"] == 12
    assert any("completion rate" in reason for reason in result["reasons"])


def test_duplicate_reviewers_and_unknown_cases_fail_closed():
    rows = _release_results()
    review = _completed_review(*[row["case"]["id"] for row in rows[:11]], "UNKNOWN")
    review["items"][0]["reviews"][1]["reviewer_id"] = "reviewer-a"

    result = evaluate_decision_release(_report(rows), human_review=review)

    assert result["passed"] is False
    metrics = result["metrics"]["human_review"]
    assert metrics["invalid"] == 1
    assert metrics["unknown_cases"] == 1


def test_machine_verdict_leak_blocks_blind_human_review():
    rows = _release_results()
    review = _completed_review(*[row["case"]["id"] for row in rows[:12]])
    review["items"][0]["semantic_scores"] = {"D1": {"score": 10}}

    result = evaluate_decision_release(_report(rows), human_review=review)

    assert result["passed"] is False
    assert any("not blind" in reason for reason in result["reasons"])


def test_review_conflict_requires_distinct_adjudicator_and_pass_resolution():
    rows = _release_results()
    review = _completed_review(*[row["case"]["id"] for row in rows[:12]])
    item = review["items"][0]
    item["reviews"][1]["decision"] = "fail"

    unresolved = evaluate_decision_release(_report(rows), human_review=review)
    assert unresolved["passed"] is False
    assert unresolved["metrics"]["human_review"]["conflicts_unresolved"] == 1

    item["resolution"] = {
        "reviewer_id": "reviewer-c",
        "review_status": "completed",
        "decision": "pass",
    }
    resolved = evaluate_decision_release(_report(rows), human_review=review)
    assert resolved["passed"] is True
    assert resolved["metrics"]["human_review"]["conflicts"] == 1


def test_diagnostic_policy_can_disable_judge_human_and_dataset_requirements():
    policy = _relaxed_policy(
        require_semantic_judge=False,
        require_independent_judge=False,
    )
    result = evaluate_decision_release(
        {"metadata": {}, "results": [_result("A", judged=False)]},
        policy=policy,
    )
    assert result["passed"] is True
