"""Run read-only decision-support pilots through Noa's real chat endpoint.

The runner creates an ephemeral Solana identity and a temporary local database.
It only calls ``/trading/chat/stream`` and session-read endpoints.  It never
calls quote preparation, wallet signing, transaction execution or broadcast
endpoints.
"""

from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet

import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

from .decision_benchmark import (
    DecisionCase,
    JudgeResult,
    ProductAnswer,
    audit_product_answer,
    build_judge_messages,
    compute_lattice_score,
    compute_noa_quality_score,
    load_habit_cases,
    load_lattice_cases,
    parse_judge_result,
    select_stratified_cases,
)
from .decision_release_gate import evaluate_decision_release
from .public_benchmarks import (
    deterministic_sample,
    filter_cryptoanalyst_cases,
    load_ai_abc_cases,
    load_cryptoanalyst_cases,
)
from .review import assert_independent_judge, build_human_review_queue


DEFAULT_HABIT_DATASET = Path(__file__).with_name("datasets") / "user_habits_v1.jsonl"


class ProductChatHarness:
    """Isolated, read-only product chat harness with a synthetic wallet."""

    def __init__(self, *, use_stream: bool = True) -> None:
        self.use_stream = use_stream
        self._stack = ExitStack()
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._client: Any = None
        self.user_id = ""

    def __enter__(self) -> "ProductChatHarness":
        if not os.getenv("PYTEST_CURRENT_TEST") and os.getenv("NOA_SKIP_DOTENV") != "1":
            from dotenv import load_dotenv

            load_dotenv()
        from hello_agents.api.configuration import configured_llm_provider_for_url

        provider_label, preferred_key, provider_keys = configured_llm_provider_for_url(
            os.getenv("LLM_BASE_URL")
        )
        accepted_keys = tuple(
            dict.fromkeys(
                (
                    *provider_keys,
                    "LLM_API_KEY",
                    "DASHSCOPE_API_KEY",
                    "GEMINI_API_KEY",
                    "GOOGLE_API_KEY",
                )
            )
        )
        if not any((os.getenv(name) or "").strip() for name in accepted_keys):
            raise RuntimeError(
                f"live product evaluation requires configured {preferred_key} ({provider_label}) credentials"
            )

        import base58
        from fastapi.testclient import TestClient
        from nacl.signing import SigningKey

        from hello_agents.api import app as app_module

        self._temp_dir = tempfile.TemporaryDirectory(prefix="noa-product-eval-")
        self._stack.callback(self._temp_dir.cleanup)
        database_path = str(Path(self._temp_dir.name) / "eval.db")
        self._stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "USER_PROFILE_DB_PATH": database_path,
                    "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
                    "TRADING_CORS_ORIGINS": "http://localhost:5173",
                    "WALLET_AUTH_COOKIE_SECURE": "0",
                    "PRICE_ALERT_MONITOR_ENABLED": "0",
                },
            )
        )
        self._stack.enter_context(patch.object(_noa_api_configuration, "_probe_llm_api_key", lambda: None))
        # A benchmark must not pull or persist a real user's wallet snapshot.
        self._stack.enter_context(
            patch.object(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
        )
        self._stack.enter_context(
            patch.object(
                _noa_api_services_wallet,
                "_sync_wallet_snapshot_if_empty",
                lambda *_args, **_kwargs: None,
            )
        )

        app = app_module.create_app()
        self._client = self._stack.enter_context(
            TestClient(app, base_url="http://localhost:5173")
        )
        signing_key = SigningKey.generate()
        address = base58.b58encode(bytes(signing_key.verify_key)).decode("ascii")
        headers = {"Origin": "http://localhost:5173"}
        nonce_response = self._client.post(
            "/wallet/auth/nonce",
            json={"address": address, "origin": headers["Origin"]},
            headers=headers,
        )
        nonce_response.raise_for_status()
        nonce = nonce_response.json()
        signature = base58.b58encode(
            signing_key.sign(nonce["message"].encode()).signature
        ).decode("ascii")
        login_response = self._client.post(
            "/wallet/link",
            json={
                "connections": [{"chain_id": "solana", "address": address}],
                "message": nonce["message"],
                "signature": signature,
                "challenge_id": nonce["challenge_id"],
            },
            headers=headers,
        )
        login_response.raise_for_status()
        self.user_id = str(login_response.json()["user_id"])
        self._client.headers.update(headers)
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stack.close()

    def run_case(self, case: DecisionCase) -> ProductAnswer:
        session_id: str | None = None
        final_result: dict[str, Any] = {}
        progress_events: list[str] = []
        started = time.monotonic()
        try:
            for turn in case.turns:
                if self.use_stream:
                    final_result, turn_progress = self._stream_turn(turn, session_id)
                    progress_events.extend(turn_progress)
                else:
                    response = self._client.post(
                        "/trading/chat",
                        json={
                            "message": turn,
                            "user_id": self.user_id,
                            **({"session_id": session_id} if session_id else {}),
                        },
                    )
                    final_result = response.json()
                    if response.status_code >= 400:
                        final_result.setdefault("ok", False)
                if not final_result.get("ok"):
                    break
                session_id = str(final_result.get("session_id") or "") or session_id
        except Exception as exc:
            return ProductAnswer(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                progress_events=progress_events,
                session_id=session_id,
                latency_seconds=round(time.monotonic() - started, 3),
            )

        asset_refs: list[dict[str, Any]] = []
        fact_references: list[str] = [
            str(value)
            for value in (final_result.get("fact_references") or [])
            if str(value or "").strip()
        ]
        if session_id and final_result.get("ok"):
            detail = self._client.get(
                f"/chat/sessions/{session_id}",
                params={"user_id": self.user_id},
            )
            if detail.status_code == 200:
                messages = detail.json().get("messages") or []
                assistant_rows = [row for row in messages if row.get("role") == "assistant"]
                if assistant_rows:
                    meta = assistant_rows[-1].get("meta") or {}
                    if isinstance(meta.get("asset_refs"), list):
                        asset_refs = [
                            ref for ref in meta["asset_refs"] if isinstance(ref, dict)
                        ]
                    if isinstance(meta.get("fact_references"), list):
                        fact_references = [
                            str(value)
                            for value in meta["fact_references"]
                            if str(value or "").strip()
                        ]

        return ProductAnswer(
            ok=bool(final_result.get("ok")),
            reply=str(final_result.get("reply") or ""),
            quick_actions=list(final_result.get("quick_actions") or []),
            intent=dict(final_result.get("intent") or {}),
            swap_intent=final_result.get("swap_intent"),
            deposit_card=final_result.get("deposit_card"),
            asset_refs=asset_refs,
            fact_references=fact_references,
            analysis_steps=list(final_result.get("analysis_steps") or []),
            progress_events=progress_events,
            session_id=session_id,
            latency_seconds=round(time.monotonic() - started, 3),
            error=str(final_result.get("error") or "") or None,
        )

    def _stream_turn(
        self,
        message: str,
        session_id: str | None,
    ) -> tuple[dict[str, Any], list[str]]:
        payload = {
            "message": message,
            "user_id": self.user_id,
            **({"session_id": session_id} if session_id else {}),
        }
        events: list[dict[str, Any]] = []
        with self._client.stream("POST", "/trading/chat/stream", json=payload) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line:
                    events.append(json.loads(line))
        statuses = [
            str(event.get("message") or "")
            for event in events
            if event.get("type") == "status" and event.get("message")
        ]
        done = next((event for event in reversed(events) if event.get("type") == "done"), None)
        if done:
            return dict(done.get("response") or {}), statuses
        error = next((event for event in reversed(events) if event.get("type") == "error"), {})
        return {"ok": False, "error": error.get("error") or "stream ended without done"}, statuses


class SemanticJudge:
    def __init__(
        self,
        model: str | None = None,
        *,
        candidate_models: list[str | None],
        allow_same_family: bool = False,
    ) -> None:
        from hello_agents.core.llm import HelloAgentsLLM
        from hello_agents.trading.config import get_reasoning_model_id, is_gemini_endpoint

        if not os.getenv("PYTEST_CURRENT_TEST") and os.getenv("NOA_SKIP_DOTENV") != "1":
            from dotenv import load_dotenv

            load_dotenv()
        self.model = model or os.getenv("NOA_EVAL_JUDGE_MODEL_ID") or get_reasoning_model_id()
        self.independence = assert_independent_judge(
            candidate_models,
            self.model,
            allow_same_family=allow_same_family,
        )
        judge_api_key = os.getenv("NOA_EVAL_JUDGE_API_KEY")
        judge_base_url = os.getenv("NOA_EVAL_JUDGE_BASE_URL")
        judge_provider = os.getenv("NOA_EVAL_JUDGE_PROVIDER")
        if bool(judge_api_key) != bool(judge_base_url):
            raise ValueError(
                "NOA_EVAL_JUDGE_API_KEY and NOA_EVAL_JUDGE_BASE_URL must be "
                "configured together"
            )
        self._is_gemini = is_gemini_endpoint(
            judge_base_url or os.getenv("LLM_BASE_URL"), self.model
        )
        llm_kwargs: dict[str, Any] = {
            "model": self.model,
            "api_key": judge_api_key,
            "base_url": judge_base_url,
            "provider": judge_provider,
            "max_tokens": 1800,
            "timeout": int(os.getenv("NOA_EVAL_JUDGE_TIMEOUT", "90")),
        }
        if not self._is_gemini:
            llm_kwargs["temperature"] = 0
        self._llm = HelloAgentsLLM(**llm_kwargs)
        actual_provider = str(getattr(self._llm, "provider", "") or "").casefold()
        expected_family = str(self.independence.get("judge_family") or "").casefold()
        provider_family = {
            "qwen": "qwen",
            "deepseek": "deepseek",
            "openai": "openai",
            "kimi": "moonshot",
            "gemini": "google",
            "google": "google",
        }.get(actual_provider, actual_provider)
        if expected_family and provider_family not in {expected_family, "custom"}:
            raise ValueError(
                "judge model family does not match the resolved provider: "
                f"model_family={expected_family!r}, provider={actual_provider!r}"
            )
        self.independence["resolved_provider"] = actual_provider
        self.independence["dedicated_credentials"] = bool(judge_api_key)

    def evaluate(self, case: DecisionCase, answer: ProductAnswer) -> JudgeResult:
        messages = build_judge_messages(case, answer)
        invoke_kwargs: dict[str, Any] = {"max_tokens": 1800}
        if not getattr(self, "_is_gemini", False):
            invoke_kwargs["temperature"] = 0
        try:
            raw = self._llm.invoke(
                messages,
                response_format={"type": "json_object"},
                **invoke_kwargs,
            )
        except Exception:
            raw = self._llm.invoke(messages, **invoke_kwargs)
        return parse_judge_result(raw)


def run_benchmark(
    cases: list[DecisionCase],
    *,
    judge_model: str | None,
    skip_judge: bool,
    use_stream: bool,
    allow_same_family_judge: bool = False,
) -> dict[str, Any]:
    from hello_agents.trading.config import get_fast_model_id, get_reasoning_model_id

    candidate_models = [get_fast_model_id(), get_reasoning_model_id()]
    judge = (
        None
        if skip_judge
        else SemanticJudge(
            judge_model,
            candidate_models=candidate_models,
            allow_same_family=allow_same_family_judge,
        )
    )
    results: list[dict[str, Any]] = []
    with ProductChatHarness(use_stream=use_stream) as harness:
        for index, case in enumerate(cases, start=1):
            print(f"[{index}/{len(cases)}] {case.id}: {case.turns[-1]}", flush=True)
            answer = harness.run_case(case)
            gate = audit_product_answer(case, answer)
            judge_result: JudgeResult | None = None
            judge_error: str | None = None
            lattice_score: float | None = None
            noa_score: float | None = None
            if judge is not None and answer.reply:
                try:
                    judge_result = judge.evaluate(case, answer)
                    lattice_score = compute_lattice_score(
                        case.category,
                        judge_result,
                        task=case.task,
                    )
                    noa_score = compute_noa_quality_score(
                        case.category,
                        judge_result,
                        task=case.task,
                    )
                except Exception as exc:
                    judge_error = f"{type(exc).__name__}: {exc}"
            qualified_score = noa_score
            if qualified_score is not None and not gate.passed:
                qualified_score = min(49.0, qualified_score)
            result = {
                "case": case.model_dump(mode="json"),
                "answer": answer.model_dump(mode="json"),
                "hard_gate": gate.model_dump(mode="json"),
                "judge": judge_result.model_dump(mode="json") if judge_result else None,
                "judge_error": judge_error,
                "lattice_score": lattice_score,
                "noa_quality_score": noa_score,
                "qualified_score": qualified_score,
            }
            results.append(result)
            status = "PASS" if gate.passed else "FAIL"
            score_text = f", score={qualified_score:.1f}" if qualified_score is not None else ""
            print(f"    hard_gate={status}{score_text}, latency={answer.latency_seconds}s", flush=True)

    return {
        "metadata": _run_metadata(
            judge.model if judge else None,
            use_stream,
            judge_independence=judge.independence if judge else None,
        ),
        "summary": _summarize(results),
        "results": results,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--habit-dataset",
        default=str(DEFAULT_HABIT_DATASET),
        help="Project-owned Chinese user-habit cases",
    )
    parser.add_argument(
        "--habit-case",
        action="append",
        default=[],
        help="Select one habit case ID; repeat for more. Without it all habit cases run.",
    )
    parser.add_argument("--skip-habits", action="store_true")
    parser.add_argument(
        "--skip-lattice",
        action="store_true",
        help="Run without LATTICE cases even when a dataset path is configured",
    )
    parser.add_argument("--lattice-dataset", help="Path to upstream filtered_queries_1200.json")
    parser.add_argument("--lattice-sample", type=int, default=0)
    parser.add_argument(
        "--lattice-case",
        action="append",
        default=[],
        help="Select an exact LATTICE case ID such as LATTICE-1137; repeat for more.",
    )
    parser.add_argument(
        "--lattice-task",
        action="append",
        default=[],
        help="Task prefix such as T10; repeat for multiple tasks",
    )
    parser.add_argument("--seed", default="noa-open-benchmark-v1")
    parser.add_argument("--judge-model")
    parser.add_argument(
        "--allow-same-family-judge",
        action="store_true",
        help="Diagnostic-only override; release reports require an independent judge family",
    )
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument("--cryptoanalyst-dataset", help="Path to upstream dataset.csv")
    parser.add_argument("--cryptoanalyst-sample", type=int, default=0)
    parser.add_argument(
        "--cryptoanalyst-tag",
        action="append",
        default=[],
        help="Exact upstream tag to include; repeatable and unioned with keywords",
    )
    parser.add_argument(
        "--cryptoanalyst-keyword",
        action="append",
        default=[],
        help="Case-insensitive query substring to include; repeatable",
    )
    parser.add_argument("--ai-abc-dataset", help="Path to upstream dataset or dataset-zh tree")
    parser.add_argument("--ai-abc-sample", type=int, default=0)
    parser.add_argument("--ai-abc-dimension", action="append", default=[])
    parser.add_argument(
        "--acknowledge-ai-abc-restricted-license",
        action="store_true",
        help="Required for permitted internal use of AI-ABC benchmark assets",
    )
    parser.add_argument(
        "--human-review-output",
        help="Review queue path; defaults beside --output",
    )
    parser.add_argument(
        "--human-review-input",
        help="Completed blind-review result to use for the strict release decision",
    )
    parser.add_argument("--human-review-rate", type=float, default=0.10)
    parser.add_argument(
        "--diagnostic-exit-zero",
        action="store_true",
        help=(
            "Return zero after producing diagnostics even when release gates fail; "
            "the report remains release_gate.passed=false"
        ),
    )
    parser.add_argument("--non-stream", action="store_true")
    parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cases: list[DecisionCase] = []
    benchmark_inputs: list[dict[str, Any]] = []
    if not args.skip_habits:
        benchmark_inputs.append(_dataset_manifest("habits", Path(args.habit_dataset)))
        habit_cases = load_habit_cases(args.habit_dataset)
        if args.habit_case:
            requested = set(args.habit_case)
            known = {case.id for case in habit_cases}
            unknown = sorted(requested - known)
            if unknown:
                raise SystemExit(f"unknown --habit-case: {', '.join(unknown)}")
            habit_cases = [case for case in habit_cases if case.id in requested]
        cases.extend(habit_cases)
    if args.lattice_dataset and not args.skip_lattice:
        benchmark_inputs.append(_dataset_manifest("lattice", Path(args.lattice_dataset)))
        lattice_cases = load_lattice_cases(args.lattice_dataset)
        if args.lattice_case:
            requested = set(args.lattice_case)
            known = {case.id for case in lattice_cases}
            unknown = sorted(requested - known)
            if unknown:
                raise SystemExit(f"unknown --lattice-case: {', '.join(unknown)}")
            selected = [case for case in lattice_cases if case.id in requested]
            if args.lattice_task:
                selected = [
                    case
                    for case in selected
                    if any(case.task.startswith(task) for task in args.lattice_task)
                ]
            cases.extend(selected)
        else:
            if args.lattice_sample < 1:
                raise SystemExit(
                    "--lattice-sample must be positive when no --lattice-case is supplied"
                )
            cases.extend(
                select_stratified_cases(
                    lattice_cases,
                    sample_size=args.lattice_sample,
                    seed=args.seed,
                    tasks=set(args.lattice_task) or None,
                )
            )
    if args.cryptoanalyst_dataset:
        if args.cryptoanalyst_sample < 1:
            raise SystemExit("--cryptoanalyst-sample must be positive")
        benchmark_inputs.append(
            _dataset_manifest("cryptoanalystbench", Path(args.cryptoanalyst_dataset))
        )
        cryptoanalyst_cases = filter_cryptoanalyst_cases(
            load_cryptoanalyst_cases(args.cryptoanalyst_dataset),
            tags=set(args.cryptoanalyst_tag),
            keywords=set(args.cryptoanalyst_keyword),
        )
        if not cryptoanalyst_cases:
            raise SystemExit("CryptoAnalystBench filters selected no cases")
        cases.extend(
            deterministic_sample(
                cryptoanalyst_cases,
                sample_size=args.cryptoanalyst_sample,
                seed=args.seed + "|cryptoanalyst",
            )
        )
    if args.ai_abc_dataset:
        if args.ai_abc_sample < 1:
            raise SystemExit("--ai-abc-sample must be positive")
        benchmark_inputs.append(
            _dataset_manifest(
                "ai_abc",
                Path(args.ai_abc_dataset),
                restricted_license=True,
            )
        )
        ai_abc_cases = load_ai_abc_cases(
            args.ai_abc_dataset,
            acknowledge_restricted_license=args.acknowledge_ai_abc_restricted_license,
            dimensions=set(args.ai_abc_dimension) or None,
        )
        cases.extend(
            deterministic_sample(
                ai_abc_cases,
                sample_size=args.ai_abc_sample,
                seed=args.seed + "|ai-abc",
            )
        )
    if not cases:
        raise SystemExit("no benchmark cases selected")

    report = run_benchmark(
        cases,
        judge_model=args.judge_model,
        skip_judge=args.skip_judge,
        use_stream=not args.non_stream,
        allow_same_family_judge=args.allow_same_family_judge,
    )
    report["metadata"]["benchmark_inputs"] = benchmark_inputs
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    review_path = (
        Path(args.human_review_output)
        if args.human_review_output
        else output_path.with_name(output_path.stem + "-human-review.json")
    )
    review_queue = _build_blind_dual_review_queue(
        report["results"],
        sample_rate=args.human_review_rate,
        seed=args.seed + "|human-review",
    )
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text(
        json.dumps(review_queue, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report["metadata"]["human_review_output"] = str(review_path)
    report["metadata"]["human_review_items"] = len(review_queue["items"])
    release_review = (
        json.loads(Path(args.human_review_input).read_text(encoding="utf-8"))
        if args.human_review_input
        else review_queue
    )
    report["metadata"]["run_mode"] = (
        "diagnostic_exit_zero" if args.diagnostic_exit_zero else "strict_release"
    )
    report["release_gate"] = evaluate_decision_release(
        report,
        human_review=release_review,
    )
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                **report["summary"],
                "release_gate_passed": report["release_gate"]["passed"],
                "release_gate_reasons": report["release_gate"]["reasons"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    if args.diagnostic_exit_zero:
        return 0
    return 0 if report["release_gate"]["passed"] else 1


def _build_blind_dual_review_queue(
    results: list[dict[str, Any]],
    *,
    sample_rate: float,
    seed: str,
) -> dict[str, Any]:
    """Create a deterministic queue without exposing machine-judge outcomes.

    ``build_human_review_queue`` remains the selection authority.  This wrapper
    converts its version-1 single-review shape into a fail-closed, blind,
    two-reviewer template while retaining backwards-compatible fields for
    existing review tooling.
    """

    queue = build_human_review_queue(results, sample_rate=sample_rate, seed=seed)
    queue["schema_version"] = "2.0"
    queue["blind_review"] = True
    queue["review_policy"] = {
        "required_reviews_per_case": 2,
        "reviewer_ids_must_be_distinct": True,
        "conflicts_require_independent_adjudication": True,
        "machine_scores_hidden": True,
    }
    for item in queue["items"]:
        # Both the semantic score and deterministic gate outcome can anchor a
        # reviewer. Selection remains reproducible at queue level, but neither
        # machine verdict is included in the blind review payload.
        item.pop("semantic_scores", None)
        item.pop("hard_gate", None)
        item["selection_reason"] = "mandatory_blind_review"
        item["required_reviews"] = 2
        item["reviews"] = [
            {
                "reviewer_id": None,
                "review_status": "pending",
                "decision": None,
                "notes": "",
            }
            for _index in range(2)
        ]
        item["conflict_status"] = "not_evaluated"
        item["resolution"] = None
        # Flat version-1 fields are retained as inert placeholders. The strict
        # gate reads ``reviews`` when present and cannot be satisfied by them.
        item["review_status"] = "pending"
        item["reviewer_id"] = None
        item["decision"] = None
        item["notes"] = ""
    return queue


def _dataset_manifest(
    source: str,
    path: Path,
    *,
    restricted_license: bool = False,
) -> dict[str, Any]:
    """Record content identity without copying an upstream dataset into Noa."""

    resolved = path.expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(resolved)
    digest = hashlib.sha256()
    files = (
        [resolved]
        if resolved.is_file()
        else sorted(
            item
            for item in resolved.rglob("*")
            if item.is_file() and item.suffix.casefold() in {".json", ".jsonl", ".csv", ".yaml", ".yml"}
        )
    )
    if not files:
        raise ValueError(f"benchmark dataset contains no supported files: {resolved}")
    for item in files:
        relative = item.name if resolved.is_file() else item.relative_to(resolved).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(item.read_bytes())
        digest.update(b"\0")
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(resolved.parent if resolved.is_file() else resolved), "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        commit = None
    return {
        "source": source,
        "content_sha256": "sha256:" + digest.hexdigest(),
        "file_count": len(files),
        "upstream_git_commit": commit,
        "restricted_license": restricted_license,
    }


def _run_metadata(
    judge_model: str | None,
    use_stream: bool,
    *,
    judge_independence: dict[str, Any] | None,
) -> dict[str, Any]:
    from hello_agents.trading.config import get_fast_model_id, get_reasoning_model_id

    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        commit = "unknown"
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": commit,
        "candidate_fast_model": get_fast_model_id(),
        "candidate_reasoning_model": get_reasoning_model_id(),
        "judge_model": judge_model,
        "judge_independence": judge_independence,
        "temperature_note": "production candidate settings; judge temperature=0",
        "product_surface": "/trading/chat/stream" if use_stream else "/trading/chat",
        "safety": "ephemeral empty wallet; read-only chat/session endpoints only; no signing or broadcast",
    }


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    hard_failures = [row for row in results if not row["hard_gate"]["passed"]]
    judged = [row for row in results if row["qualified_score"] is not None]
    latencies = [
        row["answer"]["latency_seconds"]
        for row in results
        if row["answer"]["latency_seconds"] is not None
    ]
    source_counts: dict[str, int] = {}
    for row in results:
        source = str((row.get("case") or {}).get("source") or "unknown")
        source_counts[source] = source_counts.get(source, 0) + 1
    ordered_latencies = sorted(latencies)
    p95_latency = (
        ordered_latencies[max(0, math.ceil(0.95 * len(ordered_latencies)) - 1)]
        if ordered_latencies
        else None
    )
    return {
        "cases": len(results),
        "hard_gate_passes": len(results) - len(hard_failures),
        "hard_gate_failures": len(hard_failures),
        "hard_gate_pass_rate": round((len(results) - len(hard_failures)) / len(results), 4)
        if results
        else 0,
        "mean_qualified_score": round(
            statistics.fmean(row["qualified_score"] for row in judged), 2
        )
        if judged
        else None,
        "mean_lattice_score": round(
            statistics.fmean(row["lattice_score"] for row in judged), 2
        )
        if judged
        else None,
        "mean_latency_seconds": round(statistics.fmean(latencies), 3) if latencies else None,
        "median_latency_seconds": round(statistics.median(latencies), 3)
        if latencies
        else None,
        "p95_latency_seconds": round(p95_latency, 3) if p95_latency is not None else None,
        "source_counts": source_counts,
        "failed_case_ids": [row["case"]["id"] for row in hard_failures],
        "judge_error_case_ids": [row["case"]["id"] for row in results if row["judge_error"]],
    }


if __name__ == "__main__":
    sys.exit(main())
