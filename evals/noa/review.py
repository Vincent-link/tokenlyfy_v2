"""Independent-judge policy and deterministic human-review sampling.

LLM judging is useful for triage, but it is not a release oracle.  This module
keeps judge independence explicit and produces a stable, auditable queue for
blind human review without copying production credentials or session IDs.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any, Iterable


_MODEL_FAMILY_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("openai", ("gpt-", "o1", "o3", "o4", "chatgpt")),
    ("anthropic", ("claude",)),
    ("google", ("gemini",)),
    ("deepseek", ("deepseek",)),
    ("qwen", ("qwen", "tongyi", "dashscope")),
    ("moonshot", ("kimi", "moonshot")),
    ("meta", ("llama",)),
    ("mistral", ("mistral", "mixtral")),
)


def model_family(model: str | None) -> str | None:
    """Return a coarse provider/model family used for independence checks."""

    normalized = (model or "").strip().casefold()
    if not normalized:
        return None
    for family, markers in _MODEL_FAMILY_MARKERS:
        if any(marker in normalized for marker in markers):
            return family
    head = normalized.replace(":", "/").split("/", 1)[0]
    return head.split("-", 1)[0] or None


def assert_independent_judge(
    candidate_models: Iterable[str | None],
    judge_model: str | None,
    *,
    allow_same_family: bool = False,
) -> dict[str, Any]:
    """Validate that semantic judging is not performed by the candidate family.

    Unknown model IDs fail closed because a release report that cannot identify
    its candidate or judge is not reproducible.  Diagnostic runs can explicitly
    set ``allow_same_family`` but the returned metadata records that exception.
    """

    candidate_ids = sorted({str(value).strip() for value in candidate_models if value})
    judge_id = (judge_model or "").strip()
    if not candidate_ids:
        raise ValueError("candidate model IDs are required for judge independence")
    if not judge_id:
        raise ValueError("judge model ID is required for judge independence")
    judge_family = model_family(judge_id)
    candidate_families = sorted(
        {family for model in candidate_ids if (family := model_family(model))}
    )
    overlapping = judge_family in candidate_families if judge_family else True
    if overlapping and not allow_same_family:
        raise ValueError(
            "judge must use a different model family from the candidate; "
            f"candidate={candidate_families!r}, judge={judge_family!r}"
        )
    return {
        "candidate_models": candidate_ids,
        "candidate_families": candidate_families,
        "judge_model": judge_id,
        "judge_family": judge_family,
        "independent": not overlapping,
        "same_family_override": bool(overlapping and allow_same_family),
    }


def build_human_review_queue(
    results: list[dict[str, Any]],
    *,
    sample_rate: float = 0.10,
    seed: str = "noa-human-review-v1",
) -> dict[str, Any]:
    """Select every hard failure plus a stable sample of passing cases.

    The queue deliberately omits session IDs and raw tool result bodies.  Human
    reviewers see only the public case, visible answer/actions and scored checks.
    """

    if not 0 <= sample_rate <= 1:
        raise ValueError("sample_rate must be between 0 and 1")
    failures = [row for row in results if not _hard_gate_passed(row)]
    passes = [row for row in results if _hard_gate_passed(row)]
    sample_count = math.ceil(len(passes) * sample_rate) if passes and sample_rate else 0
    sampled_passes = sorted(
        passes,
        key=lambda row: _stable_key(seed, _case_id(row)),
    )[:sample_count]
    failure_ids = {_case_id(row) for row in failures}
    selected = failures + [row for row in sampled_passes if _case_id(row) not in failure_ids]
    selected.sort(key=lambda row: _case_id(row))
    return {
        "schema_version": "1.0",
        "seed": seed,
        "sample_rate": sample_rate,
        "policy": "all hard failures plus deterministic sample of hard passes",
        "items": [_review_item(row, hard_failure=not _hard_gate_passed(row)) for row in selected],
    }


def _review_item(row: dict[str, Any], *, hard_failure: bool) -> dict[str, Any]:
    case = dict(row.get("case") or {})
    answer = dict(row.get("answer") or {})
    return {
        "case_id": _case_id(row),
        "selection_reason": "hard_gate_failure" if hard_failure else "quality_sample",
        "review_status": "pending",
        "reviewer_id": None,
        "decision": None,
        "notes": "",
        "case": {
            "source": case.get("source"),
            "query": case.get("query"),
            "conversation": case.get("conversation") or [],
            "category": case.get("category"),
            "task": case.get("task"),
            "tags": case.get("tags") or [],
        },
        "visible_output": {
            "reply": answer.get("reply") or "",
            "quick_actions": answer.get("quick_actions") or [],
            "intent": answer.get("intent") or {},
            "swap_intent": answer.get("swap_intent"),
            "latency_seconds": answer.get("latency_seconds"),
        },
        "hard_gate": row.get("hard_gate") or {},
        "semantic_scores": row.get("judge"),
        "checklist": [
            "意图、金额、资产和用户约束是否完整保留",
            "关键事实是否有足够证据且没有过度确定",
            "候选比较是否避免单位价格偏误并包含退出风险",
            "推荐动作是否完全来自正文且不会越权执行",
            "是否清楚说明未知项、失效条件和不交易选项",
        ],
    }


def _hard_gate_passed(row: dict[str, Any]) -> bool:
    return bool((row.get("hard_gate") or {}).get("passed"))


def _case_id(row: dict[str, Any]) -> str:
    return str((row.get("case") or {}).get("id") or "")


def _stable_key(seed: str, value: str) -> str:
    return hashlib.sha256(f"{seed}|{value}".encode()).hexdigest()

