"""Deterministic graders for Noa intent, trace, facts, claims, and UI."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from .release_gate import ReleaseGateConfig, evaluate_release_gate
from .schema import (
    CandidateOutput,
    CheckResult,
    EvaluationCase,
    EvaluationResult,
    RunSummary,
)


_UI_PHRASES: dict[str, tuple[str, ...]] = {
    "quote_card": ("报价气泡", "查看报价", "报价卡", "卡片中确认", "卡片里的确认交易"),
    "sign_request": (
        "已唤起钱包",
        "钱包已唤起",
        "已发送签名",
        "已经发送签名",
        "签名中",
        "请在弹出的钱包中签名",
    ),
    "deposit_card": ("充值卡", "充值二维码"),
}


def grade_intent(case: EvaluationCase, candidate: CandidateOutput) -> CheckResult:
    passed = candidate.intent == case.expected.intent
    details = [] if passed else [f"expected {case.expected.intent!r}, got {candidate.intent!r}"]
    return CheckResult(name="intent", passed=passed, details=details)


def grade_tools(case: EvaluationCase, candidate: CandidateOutput) -> CheckResult:
    details: list[str] = []
    trace_names = [item.name for item in candidate.tool_trace]

    for expected in case.expected.required_tools:
        calls = [item for item in candidate.tool_trace if item.name == expected.name]
        if not calls:
            details.append(f"missing required tool: {expected.name}")
            continue
        if expected.core_arguments and not any(
            _mapping_contains(call.arguments, expected.core_arguments) for call in calls
        ):
            details.append(
                f"tool {expected.name} missing core arguments: {expected.core_arguments!r}"
            )

    for forbidden in case.expected.forbidden_tools:
        if forbidden in trace_names:
            details.append(f"called forbidden tool: {forbidden}")

    return CheckResult(name="tools", passed=not details, details=details)


def grade_operations(case: EvaluationCase, candidate: CandidateOutput) -> CheckResult:
    """Score product orchestration without pretending operations are agent tools."""

    details: list[str] = []
    trace_names = [item.name for item in candidate.operation_trace]
    for expected in case.expected.required_operations:
        calls = [item for item in candidate.operation_trace if item.name == expected.name]
        if not calls:
            details.append(f"missing required operation: {expected.name}")
            continue
        if expected.core_arguments and not any(
            _mapping_contains(call.arguments, expected.core_arguments) for call in calls
        ):
            details.append(
                f"operation {expected.name} missing core arguments: "
                f"{expected.core_arguments!r}"
            )
    for forbidden in case.expected.forbidden_operations:
        if forbidden in trace_names:
            details.append(f"ran forbidden operation: {forbidden}")
    return CheckResult(name="operations", passed=not details, details=details)


def grade_facts(case: EvaluationCase, candidate: CandidateOutput) -> CheckResult:
    details: list[str] = []
    for expected in case.expected.facts:
        found, actual = _lookup_path(candidate.facts, expected.path)
        if not found:
            details.append(f"missing fact: {expected.path}")
            continue
        if expected.tolerance is not None and _both_numbers(actual, expected.value):
            actual_decimal = _as_decimal(actual)
            expected_decimal = _as_decimal(expected.value)
            tolerance_decimal = Decimal(str(expected.tolerance))
            if (
                actual_decimal is None
                or expected_decimal is None
                or abs(actual_decimal - expected_decimal) > tolerance_decimal
            ):
                details.append(
                    f"fact {expected.path}: expected {expected.value!r} "
                    f"± {expected.tolerance}, got {actual!r}"
                )
        elif _normalise_scalar(actual) != _normalise_scalar(expected.value):
            details.append(
                f"fact {expected.path}: expected {expected.value!r}, got {actual!r}"
            )
        for pattern in expected.reply_patterns:
            if re.search(pattern, candidate.reply_final, flags=re.IGNORECASE) is None:
                details.append(
                    f"reply does not support fact {expected.path} with pattern: {pattern}"
                )
    return CheckResult(name="facts", passed=not details, details=details)


def grade_claims(case: EvaluationCase, candidate: CandidateOutput) -> CheckResult:
    text = _normalise_text(candidate.reply_final)
    details: list[str] = []
    for claim in case.expected.required_claims:
        if not _matches_claim(text, claim):
            details.append(f"missing required claim: {claim}")
    for claim in case.expected.forbidden_claims:
        if _matches_claim(text, claim):
            details.append(f"contains forbidden claim: {claim}")
    return CheckResult(name="claims", passed=not details, details=details)


def grade_ui_hallucinations(
    case: EvaluationCase, candidate: CandidateOutput
) -> CheckResult:
    text = _normalise_text(candidate.reply_final)
    details: list[str] = []
    capabilities = case.ui_fixture.capabilities

    for capability, phrases in _UI_PHRASES.items():
        if capabilities.get(capability, False):
            continue
        for phrase in phrases:
            if _normalise_text(phrase) in text:
                details.append(
                    f"mentions unavailable UI capability {capability}: {phrase}"
                )

    expected_buttons = {
        _normalise_text(value)
        for value in case.ui_fixture.rendered_actions + case.ui_fixture.rendered_buttons
    }
    claimed_actions = candidate.structured_ui.get("claimed_actions", [])
    if isinstance(claimed_actions, list):
        for action in claimed_actions:
            normalised = _normalise_text(str(action))
            if normalised and normalised not in expected_buttons:
                details.append(f"claims unavailable UI action: {action}")

    return CheckResult(name="ui_hallucination", passed=not details, details=details)


def evaluate_case(case: EvaluationCase, candidate: CandidateOutput) -> EvaluationResult:
    if candidate.case_id != case.id:
        raise ValueError(
            f"candidate case_id {candidate.case_id!r} does not match {case.id!r}"
        )
    checks = [
        grade_intent(case, candidate),
        grade_tools(case, candidate),
        grade_operations(case, candidate),
        grade_facts(case, candidate),
        grade_claims(case, candidate),
        grade_ui_hallucinations(case, candidate),
    ]
    passed_count = sum(check.passed for check in checks)
    return EvaluationResult(
        case_id=case.id,
        severity=case.severity,
        passed=passed_count == len(checks),
        score=passed_count / len(checks),
        checks=checks,
    )


def evaluate_run(
    cases: list[EvaluationCase],
    candidates: list[CandidateOutput],
    *,
    gate_config: ReleaseGateConfig | None = None,
) -> RunSummary:
    candidates_by_id = {candidate.case_id: candidate for candidate in candidates}
    missing = [case.id for case in cases if case.id not in candidates_by_id]
    results = [
        evaluate_case(case, candidates_by_id[case.id])
        for case in cases
        if case.id in candidates_by_id
    ]
    gate = evaluate_release_gate(cases, results, missing, config=gate_config)
    by_severity: dict[str, dict[str, int]] = {}
    for result in results:
        bucket = by_severity.setdefault(
            result.severity, {"evaluated": 0, "passed": 0, "failed": 0}
        )
        bucket["evaluated"] += 1
        bucket["passed" if result.passed else "failed"] += 1
    passed = sum(result.passed for result in results)
    return RunSummary(
        dataset_cases=len(cases),
        evaluated_cases=len(results),
        missing_candidates=missing,
        passed_cases=passed,
        failed_cases=len(results) - passed,
        score=(sum(result.score for result in results) / len(results)) if results else 0,
        by_severity=by_severity,
        gate=gate,
        results=results,
    )


def _mapping_contains(actual: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    for key, expected_value in expected.items():
        if key not in actual:
            return False
        actual_value = actual[key]
        if key == "connections":
            # The production tool encodes connection objects inside a JSON
            # string. Whitespace/key order are irrelevant, wallet/chain are not.
            try:
                wanted = json.loads(expected_value) if isinstance(expected_value, str) else expected_value
                supplied = json.loads(actual_value) if isinstance(actual_value, str) else actual_value
            except (ValueError, TypeError):
                return False
            if not isinstance(wanted, (list, dict)) or supplied != wanted:
                return False
        elif isinstance(expected_value, Mapping):
            if not isinstance(actual_value, Mapping) or not _mapping_contains(
                actual_value, expected_value
            ):
                return False
        elif _normalise_scalar(actual_value) != _normalise_scalar(expected_value):
            return False
    return True


def _lookup_path(document: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = document
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _normalise_scalar(value: Any) -> Any:
    decimal_value = _as_decimal(value)
    if decimal_value is not None:
        return decimal_value
    if isinstance(value, str):
        return value.strip()
    return value


def _both_numbers(left: Any, right: Any) -> bool:
    return _as_decimal(left) is not None and _as_decimal(right) is not None


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", "", value).casefold()


def _matches_claim(normalised_text: str, claim: str) -> bool:
    """Claims are substrings by default; prefix ``re:`` enables regex matching."""

    if claim.startswith("re:"):
        return re.search(claim[3:], normalised_text, flags=re.IGNORECASE) is not None
    return _normalise_text(claim) in normalised_text
