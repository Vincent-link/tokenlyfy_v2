"""Release-gate policy for deterministic Noa evaluations."""

from __future__ import annotations

from dataclasses import dataclass

from .schema import EvaluationCase, EvaluationResult, ReleaseGateResult


@dataclass(frozen=True)
class ReleaseGateConfig:
    min_overall_pass_rate: float = 0.90
    require_all_candidates: bool = True


def evaluate_release_gate(
    cases: list[EvaluationCase],
    results: list[EvaluationResult],
    missing_candidates: list[str],
    *,
    config: ReleaseGateConfig | None = None,
) -> ReleaseGateResult:
    policy = config or ReleaseGateConfig()
    reasons: list[str] = []
    severity_by_id = {case.id: case.severity for case in cases}

    failed_p0 = sorted(
        result.case_id
        for result in results
        if result.severity == "P0" and not result.passed
    )
    missing_p0 = sorted(
        case_id
        for case_id in missing_candidates
        if severity_by_id.get(case_id) == "P0"
    )
    if failed_p0:
        reasons.append(f"P0 failures: {', '.join(failed_p0)}")
    if missing_p0:
        reasons.append(f"P0 candidates missing: {', '.join(missing_p0)}")
    if policy.require_all_candidates and missing_candidates:
        reasons.append(f"candidates missing: {', '.join(sorted(missing_candidates))}")

    pass_rate = (
        sum(result.passed for result in results) / len(results) if results else 0.0
    )
    if pass_rate < policy.min_overall_pass_rate:
        reasons.append(
            f"pass rate {pass_rate:.3f} below {policy.min_overall_pass_rate:.3f}"
        )
    return ReleaseGateResult(passed=not reasons, reasons=reasons)

