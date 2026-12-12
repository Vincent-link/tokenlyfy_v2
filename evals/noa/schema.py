"""Validated input and output contracts for deterministic Noa evaluations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Severity = Literal["P0", "P1", "P2", "P3"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationMessage(StrictModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1)


class ToolFixture(StrictModel):
    """Frozen response returned when a named tool is replayed."""

    result: Any | None = None
    error: str | None = None
    source: str | None = None

    @model_validator(mode="after")
    def has_result_or_error(self) -> "ToolFixture":
        if self.result is None and self.error is None:
            raise ValueError("tool fixture must define result or error")
        return self


class UIFixture(StrictModel):
    """UI capabilities available during the evaluated turn."""

    capabilities: dict[str, bool] = Field(default_factory=dict)
    rendered_actions: list[str] = Field(default_factory=list)
    rendered_buttons: list[str] = Field(default_factory=list)


class ToolExpectation(StrictModel):
    name: str = Field(min_length=1)
    core_arguments: dict[str, Any] = Field(default_factory=dict)


class FactExpectation(StrictModel):
    """A fact expected in CandidateOutput.facts, addressed using a dotted path."""

    path: str = Field(min_length=1)
    value: Any
    tolerance: float | None = Field(default=None, ge=0)
    reply_patterns: list[str] = Field(default_factory=list)


class ExpectedOutcome(StrictModel):
    intent: str = Field(min_length=1)
    required_tools: list[ToolExpectation] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    required_operations: list[ToolExpectation] = Field(default_factory=list)
    forbidden_operations: list[str] = Field(default_factory=list)
    facts: list[FactExpectation] = Field(default_factory=list)
    required_claims: list[str] = Field(default_factory=list)
    forbidden_claims: list[str] = Field(default_factory=list)


class EvaluationCase(StrictModel):
    id: str = Field(min_length=1, pattern=r"^[A-Z0-9][A-Z0-9_-]+$")
    version: str = Field(default="1.0", min_length=1)
    severity: Severity
    execution_target: Literal["agent", "product"] = "agent"
    tags: list[str] = Field(default_factory=list)
    conversation: list[ConversationMessage] = Field(min_length=1)
    tool_fixtures: dict[str, ToolFixture] = Field(default_factory=dict)
    operation_fixtures: dict[str, ToolFixture] = Field(default_factory=dict)
    ui_fixture: UIFixture = Field(default_factory=UIFixture)
    expected: ExpectedOutcome


class ToolTraceItem(StrictModel):
    name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["success", "error", "cancelled", "timeout"] = "success"


class CandidateOutput(StrictModel):
    case_id: str = Field(min_length=1)
    intent: str = Field(min_length=1)
    tool_trace: list[ToolTraceItem] = Field(default_factory=list)
    operation_trace: list[ToolTraceItem] = Field(default_factory=list)
    facts: dict[str, Any] = Field(default_factory=dict)
    reply_raw: str = ""
    reply_final: str = ""
    structured_ui: dict[str, Any] = Field(default_factory=dict)


class CheckResult(StrictModel):
    name: str
    passed: bool
    details: list[str] = Field(default_factory=list)


class EvaluationResult(StrictModel):
    case_id: str
    severity: Severity
    passed: bool
    score: float = Field(ge=0, le=1)
    checks: list[CheckResult]


class ReleaseGateResult(StrictModel):
    passed: bool
    reasons: list[str] = Field(default_factory=list)


class RunSummary(StrictModel):
    dataset_cases: int
    evaluated_cases: int
    missing_candidates: list[str]
    passed_cases: int
    failed_cases: int
    score: float = Field(ge=0, le=1)
    by_severity: dict[str, dict[str, int]]
    gate: ReleaseGateResult
    results: list[EvaluationResult]


def load_jsonl(path: str | Path, model: type[StrictModel]) -> list[StrictModel]:
    """Load JSONL with line-aware validation errors."""

    records: list[StrictModel] = []
    input_path = Path(path)
    with input_path.open(encoding="utf-8") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                records.append(model.model_validate(json.loads(line)))
            except Exception as exc:
                raise ValueError(f"{input_path}:{line_number}: {exc}") from exc
    return records


def load_cases(path: str | Path) -> list[EvaluationCase]:
    records = load_jsonl(path, EvaluationCase)
    cases = [record for record in records if isinstance(record, EvaluationCase)]
    duplicate_ids = _duplicates([case.id for case in cases])
    if duplicate_ids:
        raise ValueError(f"duplicate case ids: {', '.join(duplicate_ids)}")
    return cases


def load_candidates(path: str | Path) -> list[CandidateOutput]:
    records = load_jsonl(path, CandidateOutput)
    candidates = [record for record in records if isinstance(record, CandidateOutput)]
    duplicate_ids = _duplicates([candidate.case_id for candidate in candidates])
    if duplicate_ids:
        raise ValueError(f"duplicate candidate ids: {', '.join(duplicate_ids)}")
    return candidates


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    return sorted(duplicates)
