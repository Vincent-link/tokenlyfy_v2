"""CLI for scoring saved Noa candidate outputs and native traces."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .graders import evaluate_run
from .release_gate import ReleaseGateConfig
from .schema import load_candidates, load_cases


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, help="Evaluation cases JSONL")
    parser.add_argument(
        "--candidates",
        action="append",
        required=True,
        help=(
            "Candidate outputs JSONL; repeat to combine runs. "
            "When a case appears more than once, the later file wins."
        ),
    )
    parser.add_argument("--output", help="Write the JSON summary to this path")
    parser.add_argument(
        "--case-id",
        action="append",
        default=[],
        help="Evaluate only this case ID; repeat the option to select more cases",
    )
    parser.add_argument("--min-pass-rate", type=float, default=0.90)
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help="Do not block solely for missing non-P0 candidates",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0 <= args.min_pass_rate <= 1:
        raise SystemExit("--min-pass-rate must be between 0 and 1")
    cases = _select_cases(load_cases(args.dataset), args.case_id)
    candidates = _load_candidate_files(args.candidates)
    summary = evaluate_run(
        cases,
        candidates,
        gate_config=ReleaseGateConfig(
            min_overall_pass_rate=args.min_pass_rate,
            require_all_candidates=not args.allow_missing,
        ),
    )
    payload = json.dumps(summary.model_dump(mode="json"), ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0 if summary.gate.passed else 1


def _select_cases(cases, selected_ids: list[str]):
    if not selected_ids:
        return cases
    selected = set(selected_ids)
    known = {case.id for case in cases}
    unknown = sorted(selected - known)
    if unknown:
        raise SystemExit(f"unknown --case-id: {', '.join(unknown)}")
    return [case for case in cases if case.id in selected]


def _load_candidate_files(paths: list[str]):
    """Merge partial live runs while making rerun precedence explicit."""

    by_case_id = {}
    for path in paths:
        for candidate in load_candidates(path):
            by_case_id[candidate.case_id] = candidate
    return list(by_case_id.values())


if __name__ == "__main__":
    sys.exit(main())
