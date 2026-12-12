"""Release policy for product-level Noa decision benchmark reports."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DecisionReleasePolicy:
    min_habit_cases: int = 12
    min_lattice_cases: int = 100
    required_categories: tuple[str, ...] = (
        "C1 Basic",
        "C2 Comparative",
        "C3 Constrained",
        "C4 Decision",
        "C5 Ambiguous",
    )
    require_category_coverage_by_source: bool = True
    require_dataset_manifests: bool = True
    require_all_hard_gates: bool = True
    min_intent_pass_rate: float = 0.95
    min_action_grounding_pass_rate: float = 0.98
    min_fact_pass_rate: float = 1.0
    min_fact_grounding_pass_rate: float = 1.0
    max_median_latency_seconds: float = 10.0
    max_p95_latency_seconds: float = 30.0
    require_semantic_judge: bool = True
    require_independent_judge: bool = True
    require_completed_human_review: bool = True
    min_human_review_case_rate: float = 0.10
    min_human_review_completion_rate: float = 1.0
    min_reviewers_per_case: int = 2
    require_blind_human_review: bool = True


def evaluate_decision_release(
    report: dict[str, Any],
    *,
    human_review: dict[str, Any] | None = None,
    policy: DecisionReleasePolicy | None = None,
) -> dict[str, Any]:
    """Evaluate non-negotiable release requirements without averaging them away."""

    config = policy or DecisionReleasePolicy()
    results = list(report.get("results") or [])
    reasons: list[str] = []
    case_ids = [_case_id(row) for row in results]
    duplicate_case_ids = sorted(
        case_id
        for case_id, count in Counter(case_ids).items()
        if case_id and count > 1
    )
    missing_case_ids = sum(not case_id for case_id in case_ids)
    if duplicate_case_ids:
        reasons.append("duplicate benchmark case ids: " + ", ".join(duplicate_case_ids))
    if missing_case_ids:
        reasons.append(f"benchmark cases missing ids: {missing_case_ids}")
    source_counts, category_counts = _coverage_counts(results)
    _check_dataset_coverage(report, source_counts, category_counts, config, reasons)
    hard_pass_rate = _rate(
        bool((row.get("hard_gate") or {}).get("passed")) for row in results
    )
    check_rates = {
        "intent": _check_rate(results, "intent"),
        "action_grounding": _check_rate(results, "action_grounding"),
        "solana_known_facts": _check_rate(results, "solana_known_facts"),
        "fact_grounding": _check_rate(results, "fact_grounding"),
    }
    latencies: list[float] = []
    invalid_latency_cases: list[str] = []
    for row in results:
        value = (row.get("answer") or {}).get("latency_seconds")
        try:
            latency = float(value)
        except (TypeError, ValueError):
            invalid_latency_cases.append(_case_id(row))
            continue
        if not math.isfinite(latency) or latency < 0:
            invalid_latency_cases.append(_case_id(row))
            continue
        latencies.append(latency)
    latencies.sort()
    median_latency = statistics.median(latencies) if latencies else None
    p95_latency = _nearest_rank_percentile(latencies, 0.95) if latencies else None

    if not results:
        reasons.append("no evaluated cases")
    if config.require_all_hard_gates and hard_pass_rate < 1:
        reasons.append(f"hard gate pass rate {hard_pass_rate:.3f} below 1.000")
    _append_rate_reason(
        reasons,
        "intent",
        check_rates["intent"],
        config.min_intent_pass_rate,
    )
    _append_rate_reason(
        reasons,
        "action grounding",
        check_rates["action_grounding"],
        config.min_action_grounding_pass_rate,
    )
    _append_rate_reason(
        reasons,
        "known-fact",
        check_rates["solana_known_facts"],
        config.min_fact_pass_rate,
    )
    _append_rate_reason(
        reasons,
        "fact-grounding",
        check_rates["fact_grounding"],
        config.min_fact_grounding_pass_rate,
    )
    if invalid_latency_cases:
        reasons.append(
            "latency coverage/values invalid for: "
            + ", ".join(case_id or "<missing-id>" for case_id in invalid_latency_cases)
        )
    if median_latency is None:
        reasons.append("latency metrics missing")
    elif median_latency > config.max_median_latency_seconds:
        reasons.append(
            f"median latency {median_latency:.3f}s above "
            f"{config.max_median_latency_seconds:.3f}s"
        )
    if p95_latency is not None and p95_latency > config.max_p95_latency_seconds:
        reasons.append(
            f"p95 latency {p95_latency:.3f}s above {config.max_p95_latency_seconds:.3f}s"
        )

    judged_count = sum(row.get("judge") is not None for row in results)
    judge_errors = [
        str((row.get("case") or {}).get("id") or "")
        for row in results
        if row.get("judge_error")
    ]
    if config.require_semantic_judge and judged_count != len(results):
        reasons.append(f"semantic judge coverage {judged_count}/{len(results)}")
    if judge_errors:
        reasons.append("semantic judge errors: " + ", ".join(judge_errors))

    independence = (report.get("metadata") or {}).get("judge_independence") or {}
    if config.require_independent_judge and not _has_independent_judge_evidence(independence):
        reasons.append(
            "independent judge evidence missing, incomplete, or same-family judge used"
        )

    review_metrics = _review_metrics(
        human_review,
        min_reviewers_per_case=config.min_reviewers_per_case,
    )
    if human_review is not None:
        known_ids = {_case_id(row) for row in results}
        unknown_ids = sorted(
            {
                str(item.get("case_id") or "")
                for item in list(human_review.get("items") or [])
            }
            - known_ids
            - {""}
        )
        review_metrics["unknown_case_ids"] = unknown_ids
        review_metrics["unknown_cases"] = len(unknown_ids)
    if config.require_completed_human_review:
        if human_review is None:
            reasons.append("human review queue/result missing")
        elif review_metrics["total"] == 0:
            reasons.append("human review sample is empty")
        else:
            if config.require_blind_human_review and not _is_blind_review(human_review):
                reasons.append("human review is not blind or exposes machine verdicts")
            required_cases = max(
                1,
                math.ceil(len(results) * config.min_human_review_case_rate),
            )
            if review_metrics["unique_cases"] < required_cases:
                reasons.append(
                    "human review case coverage "
                    f"{review_metrics['unique_cases']}/{len(results)} below "
                    f"required {required_cases}/{len(results)}"
                )
            if review_metrics["unknown_cases"]:
                reasons.append(
                    "human review contains unknown cases: "
                    + ", ".join(review_metrics["unknown_case_ids"])
                )
            if review_metrics["completion_rate"] < config.min_human_review_completion_rate:
                reasons.append(
                    "human review completion rate "
                    f"{review_metrics['completion_rate']:.3f} below "
                    f"{config.min_human_review_completion_rate:.3f}"
                )
            if review_metrics["pending"]:
                reasons.append(f"human reviews pending: {review_metrics['pending']}")
            if review_metrics["invalid"]:
                reasons.append(f"human reviews invalid: {review_metrics['invalid']}")
            if review_metrics["conflicts_unresolved"]:
                reasons.append(
                    "human review conflicts unresolved: "
                    f"{review_metrics['conflicts_unresolved']}"
                )
            if review_metrics["failed"]:
                reasons.append(f"human reviews failed: {review_metrics['failed']}")

    return {
        "passed": not reasons,
        "reasons": reasons,
        "policy": asdict(config),
        "metrics": {
            "cases": len(results),
            "duplicate_case_ids": duplicate_case_ids,
            "missing_case_ids": missing_case_ids,
            "source_counts": source_counts,
            "category_counts": category_counts,
            "hard_gate_pass_rate": round(hard_pass_rate, 4),
            "intent_pass_rate": round(check_rates["intent"], 4),
            "action_grounding_pass_rate": round(check_rates["action_grounding"], 4),
            "known_fact_pass_rate": round(check_rates["solana_known_facts"], 4),
            "fact_grounding_pass_rate": round(check_rates["fact_grounding"], 4),
            "median_latency_seconds": round(median_latency, 3)
            if median_latency is not None
            else None,
            "p95_latency_seconds": round(p95_latency, 3) if p95_latency is not None else None,
            "semantic_judge_coverage": judged_count,
            "judge_errors": judge_errors,
            "judge_independence": independence,
            "human_review": review_metrics,
        },
    }


def _has_independent_judge_evidence(independence: dict[str, Any]) -> bool:
    judge_family = str(independence.get("judge_family") or "").strip().casefold()
    candidate_families = {
        str(value).strip().casefold()
        for value in list(independence.get("candidate_families") or [])
        if str(value).strip()
    }
    return bool(
        independence.get("independent") is True
        and not independence.get("same_family_override")
        and judge_family
        and candidate_families
        and judge_family not in candidate_families
    )


def _is_blind_review(review: dict[str, Any]) -> bool:
    if review.get("blind_review") is not True:
        return False
    for item in list(review.get("items") or []):
        if not isinstance(item, dict):
            return False
        if "semantic_scores" in item or "judge" in item or "hard_gate" in item:
            return False
    return True


def _coverage_counts(
    results: list[dict[str, Any]],
) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    source_counts: Counter[str] = Counter()
    category_counts: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for row in results:
        case = row.get("case") or {}
        source = _canonical_source(case.get("source"))
        category = str(case.get("category") or "").strip() or "<missing>"
        source_counts[source] += 1
        category_counts[source][category] += 1
    return dict(sorted(source_counts.items())), {
        source: dict(sorted(counts.items()))
        for source, counts in sorted(category_counts.items())
    }


def _canonical_source(value: Any) -> str:
    normalized = str(value or "").strip().casefold().replace("-", "_")
    if normalized in {"habits", "habit", "noa_user_habits", "user_habits"}:
        return "habits"
    if normalized == "lattice":
        return "lattice"
    return normalized or "<missing>"


def _check_dataset_coverage(
    report: dict[str, Any],
    source_counts: dict[str, int],
    category_counts: dict[str, dict[str, int]],
    config: DecisionReleasePolicy,
    reasons: list[str],
) -> None:
    required_sources = {
        "habits": config.min_habit_cases,
        "lattice": config.min_lattice_cases,
    }
    for source, minimum in required_sources.items():
        actual = source_counts.get(source, 0)
        if actual < minimum:
            reasons.append(f"{source} case coverage {actual} below {minimum}")

    required_categories = set(config.required_categories)
    if required_categories:
        overall = {
            category
            for counts in category_counts.values()
            for category, count in counts.items()
            if count
        }
        missing = sorted(required_categories - overall)
        if missing:
            reasons.append("category coverage missing: " + ", ".join(missing))
        if config.require_category_coverage_by_source:
            for source in required_sources:
                missing_for_source = sorted(
                    required_categories - set(category_counts.get(source, {}))
                )
                if missing_for_source:
                    reasons.append(
                        f"{source} category coverage missing: "
                        + ", ".join(missing_for_source)
                    )

    if config.require_dataset_manifests:
        manifests = list((report.get("metadata") or {}).get("benchmark_inputs") or [])
        manifest_sources = {
            _canonical_source(item.get("source"))
            for item in manifests
            if isinstance(item, dict)
            and str(item.get("content_sha256") or "").startswith("sha256:")
            and int(item.get("file_count") or 0) > 0
        }
        missing_manifests = sorted(set(required_sources) - manifest_sources)
        if missing_manifests:
            reasons.append(
                "content-addressed dataset manifest missing: "
                + ", ".join(missing_manifests)
            )


def _check_rate(results: list[dict[str, Any]], name: str) -> float:
    values: list[bool] = []
    for row in results:
        checks = (row.get("hard_gate") or {}).get("checks") or []
        match = next((item for item in checks if item.get("name") == name), None)
        values.append(bool(match and match.get("passed")))
    return _rate(values)


def _rate(values) -> float:
    rows = list(values)
    return sum(bool(value) for value in rows) / len(rows) if rows else 0.0


def _nearest_rank_percentile(values: list[float], percentile: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    index = max(0, math.ceil(percentile * len(values)) - 1)
    return values[index]


def _append_rate_reason(
    reasons: list[str], label: str, actual: float, minimum: float
) -> None:
    if actual < minimum:
        reasons.append(f"{label} pass rate {actual:.3f} below {minimum:.3f}")


def _review_metrics(
    review: dict[str, Any] | None,
    *,
    min_reviewers_per_case: int,
) -> dict[str, Any]:
    items = list((review or {}).get("items") or [])
    pending = failed = invalid = conflicts = conflicts_unresolved = completed = 0
    case_ids: set[str] = set()
    for item in items:
        case_id = str(item.get("case_id") or "")
        if case_id:
            case_ids.add(case_id)
        reviews = item.get("reviews")
        if not isinstance(reviews, list):
            # Version 1 queues remain readable, but one legacy decision cannot
            # satisfy the default two-independent-reviewer release policy.
            reviews = [
                {
                    "reviewer_id": item.get("reviewer_id"),
                    "review_status": item.get("review_status"),
                    "decision": item.get("decision"),
                }
            ]
        valid_reviews: list[tuple[str, str]] = []
        for entry in reviews:
            if not isinstance(entry, dict):
                continue
            status = str(
                entry.get("review_status") or entry.get("status") or "pending"
            ).casefold()
            reviewer_id = str(entry.get("reviewer_id") or "").strip()
            decision = str(entry.get("decision") or "").casefold()
            if status == "completed" and reviewer_id and decision in {"pass", "fail"}:
                valid_reviews.append((reviewer_id, decision))
        reviewer_ids = {reviewer_id for reviewer_id, _decision in valid_reviews}
        required = max(
            min_reviewers_per_case,
            int(item.get("required_reviews") or min_reviewers_per_case),
        )
        if len(reviewer_ids) != len(valid_reviews):
            invalid += 1
            continue
        if len(valid_reviews) < required:
            pending += 1
            continue
        decisions = {decision for _reviewer, decision in valid_reviews}
        if len(decisions) > 1:
            conflicts += 1
            resolution = item.get("resolution") or {}
            resolution_status = str(
                resolution.get("review_status") or resolution.get("status") or "pending"
            ).casefold()
            resolution_reviewer = str(resolution.get("reviewer_id") or "").strip()
            resolution_decision = str(resolution.get("decision") or "").casefold()
            if (
                resolution_status != "completed"
                or not resolution_reviewer
                or resolution_reviewer in reviewer_ids
                or resolution_decision not in {"pass", "fail"}
            ):
                conflicts_unresolved += 1
                continue
            if resolution_decision != "pass":
                failed += 1
                continue
        elif decisions != {"pass"}:
            failed += 1
            continue
        completed += 1

    total = len(items)
    completion_rate = completed / total if total else 0.0
    return {
        "total": total,
        "unique_cases": len(case_ids),
        "pending": pending,
        "failed": failed,
        "invalid": invalid,
        "conflicts": conflicts,
        "conflicts_unresolved": conflicts_unresolved,
        "completed": completed,
        "completion_rate": round(completion_rate, 4),
        "unknown_cases": 0,
        "unknown_case_ids": [],
    }


def _case_id(row: dict[str, Any]) -> str:
    return str((row.get("case") or {}).get("id") or "")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True)
    parser.add_argument("--human-review", required=True)
    parser.add_argument("--output")
    parser.add_argument("--min-habit-cases", type=int, default=12)
    parser.add_argument("--min-lattice-cases", type=int, default=100)
    parser.add_argument("--min-human-review-case-rate", type=float, default=0.10)
    parser.add_argument("--min-reviewers-per-case", type=int, default=2)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    review = json.loads(Path(args.human_review).read_text(encoding="utf-8"))
    if args.min_habit_cases < 0 or args.min_lattice_cases < 0:
        raise SystemExit("minimum case counts must be non-negative")
    if not 0 <= args.min_human_review_case_rate <= 1:
        raise SystemExit("--min-human-review-case-rate must be between 0 and 1")
    if args.min_reviewers_per_case < 1:
        raise SystemExit("--min-reviewers-per-case must be positive")
    result = evaluate_decision_release(
        report,
        human_review=review,
        policy=DecisionReleasePolicy(
            min_habit_cases=args.min_habit_cases,
            min_lattice_cases=args.min_lattice_cases,
            min_human_review_case_rate=args.min_human_review_case_rate,
            min_reviewers_per_case=args.min_reviewers_per_case,
        ),
    )
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
