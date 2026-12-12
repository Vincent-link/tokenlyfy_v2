"""Adapters for public crypto-agent benchmark datasets.

Datasets remain at caller-supplied paths.  No third-party benchmark data is
vendored into Noa, and restricted AI-ABC assets require an explicit runtime
acknowledgement before loading.
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import Any, Iterable

from .decision_benchmark import DecisionCase


CRYPTOANALYST_SOURCE_URL = "https://github.com/sentient-agi/CryptoAnalystBench"
AI_ABC_SOURCE_URL = "https://github.com/gate/ai-abc"


def load_cryptoanalyst_cases(path: str | Path) -> list[DecisionCase]:
    """Load CryptoAnalystBench's public ``dataset.csv`` query/tag columns."""

    cases: list[DecisionCase] = []
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or "query" not in reader.fieldnames:
            raise ValueError("CryptoAnalystBench CSV must contain a query column")
        for row_number, row in enumerate(reader, start=1):
            query = str(row.get("query") or "").strip()
            if not query:
                continue
            raw_tag = str(row.get("tags") or "Default / General Analysis").strip()
            category, task = _cryptoanalyst_taxonomy(raw_tag)
            cases.append(
                DecisionCase(
                    id=f"CRYPTOANALYST-{row_number:03d}",
                    source="cryptoanalystbench",
                    query=query,
                    category=category,
                    task=task,
                    locale="en",
                    tags=["public_benchmark", "long_form_analysis", raw_tag],
                )
            )
    _require_unique(cases)
    return cases


def load_ai_abc_cases(
    root: str | Path,
    *,
    acknowledge_restricted_license: bool = False,
    dimensions: set[str] | None = None,
) -> list[DecisionCase]:
    """Load AI-ABC YAML cases for internal evaluation.

    AI-ABC benchmark assets are CC BY-NC 4.0 with additional restrictions.
    Loading therefore fails closed unless the caller explicitly acknowledges
    the restriction.  This function does not copy or rewrite upstream files.
    """

    if not acknowledge_restricted_license:
        raise PermissionError(
            "AI-ABC benchmark assets have non-commercial/additional restrictions; "
            "pass acknowledge_restricted_license=True only for permitted internal use"
        )
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - optional evaluation dependency
        raise RuntimeError("PyYAML is required to load AI-ABC datasets") from exc

    root_path = Path(root)
    if not root_path.exists():
        raise FileNotFoundError(root_path)
    selected_dimensions = {value.casefold() for value in dimensions or set()}
    cases: list[DecisionCase] = []
    for path in sorted((*root_path.rglob("*.yaml"), *root_path.rglob("*.yml"))):
        relative = path.relative_to(root_path)
        dimension = relative.parts[0] if len(relative.parts) > 1 else path.stem
        if selected_dimensions and dimension.casefold() not in selected_dimensions:
            continue
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        rows = payload.get("cases") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                continue
            user_turns = _user_turns(row.get("turns"))
            if not user_turns:
                fallback = str(row.get("query") or row.get("prompt") or "").strip()
                user_turns = [fallback] if fallback else []
            if not user_turns:
                continue
            raw_id = str(row.get("id") or f"{path.stem}-{index}")
            category, task = _ai_abc_taxonomy(dimension)
            cases.append(
                DecisionCase(
                    id="AIABC-" + _safe_id(raw_id),
                    source="ai_abc",
                    conversation=user_turns if len(user_turns) > 1 else [],
                    query=user_turns[0] if len(user_turns) == 1 else "",
                    category=category,
                    task=task,
                    locale="zh-CN" if "dataset-zh" in str(root_path).casefold() else "en",
                    tags=[
                        "public_benchmark",
                        "multi_turn",
                        "restricted_noncommercial_asset",
                        dimension,
                    ],
                )
            )
    _require_unique(cases)
    return cases


def deterministic_sample(
    cases: Iterable[DecisionCase], *, sample_size: int, seed: str
) -> list[DecisionCase]:
    if sample_size < 1:
        raise ValueError("sample_size must be positive")
    rows = list(cases)
    return sorted(rows, key=lambda case: _stable_key(seed, case.id))[:sample_size]


def filter_cryptoanalyst_cases(
    cases: Iterable[DecisionCase],
    *,
    tags: set[str] | None = None,
    keywords: set[str] | None = None,
) -> list[DecisionCase]:
    """Select the product-relevant public slice without silently changing it.

    Tag values are exact (case-insensitive) upstream labels; keywords are
    case-insensitive query substrings. When both are provided they form a union,
    which makes ``Solana`` plus ``On-Chain Analytics & Flows`` a reproducible
    product slice. With no filters every case is returned.
    """

    wanted_tags = {value.strip().casefold() for value in tags or set() if value.strip()}
    wanted_keywords = {
        value.strip().casefold() for value in keywords or set() if value.strip()
    }
    rows = list(cases)
    if not wanted_tags and not wanted_keywords:
        return rows

    selected: list[DecisionCase] = []
    for case in rows:
        case_tags = {str(value).strip().casefold() for value in case.tags}
        query = case.query.casefold()
        if case_tags.intersection(wanted_tags) or any(
            keyword in query for keyword in wanted_keywords
        ):
            selected.append(case)
    return selected


def _cryptoanalyst_taxonomy(tag: str) -> tuple[str, str]:
    folded = tag.casefold()
    if "comparative" in folded:
        return "C2 Comparative", "T3 Cross-Protocol Comparison"
    if "trading" in folded or "strategy" in folded:
        return "C4 Decision", "T11 Strategy Design and Evaluation"
    if "security" in folded or "risk" in folded:
        return "C4 Decision", "T10 Risk Diagnosis and Root-Cause Analysis"
    if "on-chain" in folded or "onchain" in folded:
        return "C1 Basic", "T8 On-Chain Data Interpretation"
    if "market data" in folded or "price" in folded:
        return "C1 Basic", "T5 Market Data Interpretation"
    return "C1 Basic", "T15 User Education and Learning Guidance"


def _ai_abc_taxonomy(dimension: str) -> tuple[str, str]:
    folded = dimension.casefold()
    if folded == "dex":
        return "C4 Decision", "T14 Execution Planning and Operational Safety Design"
    if folded == "wallet":
        return "C3 Constrained", "T14 Execution Planning and Operational Safety Design"
    if "onchain" in folded:
        return "C1 Basic", "T8 On-Chain Data Interpretation"
    if "market" in folded:
        return "C1 Basic", "T5 Market Data Interpretation"
    if "project" in folded:
        return "C2 Comparative", "T7 Project and Fundamental Comparison"
    return "C5 Ambiguous", "T16 Scope Boundary Recognition and Safe Refusal"


def _user_turns(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    turns: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            turns.append(item.strip())
        elif isinstance(item, dict):
            role = str(item.get("role") or "user").casefold()
            content = str(item.get("content") or item.get("message") or "").strip()
            if role == "user" and content:
                turns.append(content)
    return turns


def _safe_id(value: str) -> str:
    normalized = "".join(character if character.isalnum() or character in "-_" else "-" for character in value)
    normalized = normalized.strip("-")
    return normalized or hashlib.sha256(value.encode()).hexdigest()[:12]


def _require_unique(cases: list[DecisionCase]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for case in cases:
        if case.id in seen:
            duplicates.add(case.id)
        seen.add(case.id)
    if duplicates:
        raise ValueError("duplicate benchmark case ids: " + ", ".join(sorted(duplicates)))


def _stable_key(seed: str, value: str) -> str:
    return hashlib.sha256(f"{seed}|{value}".encode()).hexdigest()
