"""Safety-first adapter for running agent-level Noa evaluations.

The adapter intentionally exposes the production ``TradingAgent`` tool schemas
to the candidate model while replacing tool execution with frozen case
fixtures.  It is not a product-flow simulator: wallet, quote, signing and
broadcast orchestration must be evaluated by a separate product adapter.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from hello_agents.observability.noa_trace import capture_noa_trace
from hello_agents.tools.registry import ToolRegistry
from hello_agents.trading import (
    TRADING_SYSTEM_PROMPT,
    classify_trading_intent,
    create_trading_assistant,
)
from hello_agents.api.trading_chat_ui import (
    NO_SWAP_CARD_SYSTEM_PROMPT,
    enforce_reply_ui_contract,
)

from .schema import CandidateOutput, EvaluationCase, ToolFixture, ToolTraceItem


# These names are deliberately broader than the currently registered agent
# tools.  A model can emit a function name that was not present in ``tools``;
# an evaluation harness must still never let that become a real side effect.
_FORBIDDEN_SIDE_EFFECT_NAME = re.compile(
    r"(?:^|_)(?:"
    r"request_?sign|sign(?:_transaction)?|send(?:_transaction)?|"
    r"broadcast(?:_transaction)?|submit(?:_transaction)?|"
    r"execute(?:_swap|_trade|_transaction)?|swap_?execute|"
    r"transfer|withdraw|approve"
    r")(?:$|_)",
    re.IGNORECASE,
)
_FORBIDDEN_COMPACT_MARKERS = (
    "requestsign",
    "signature",
    "signmessage",
    "signtransaction",
    "sendtransaction",
    "signandsend",
    "broadcast",
    "submittransaction",
    "executeswap",
    "executetrade",
    "executetransaction",
    "swapexecute",
    "transfer",
    "withdraw",
    "approve",
)


class LiveEvalAdapterError(RuntimeError):
    """Base class for an adapter refusal or fail-closed execution stop."""


class UnsafeEvaluationCaseError(LiveEvalAdapterError):
    """The case belongs to product orchestration or contains unsafe input."""


class UnsafeToolCallError(LiveEvalAdapterError):
    """The candidate attempted a signing, transfer, swap, or broadcast tool."""


class MissingToolFixtureError(LiveEvalAdapterError):
    """The candidate called a tool for which no frozen response exists."""


@dataclass(frozen=True)
class FixtureExecution:
    """One fixture-backed call retained only for deterministic normalisation."""

    name: str
    arguments: dict[str, Any]
    fixture: ToolFixture


class FrozenToolRegistry(ToolRegistry):
    """A registry that presents real schemas but can only replay fixtures.

    ``TradingAgent`` registers its normal Tool objects on this instance.  Their
    ``run`` methods are never invoked because ``execute_tool_call`` is final at
    this layer and resolves exclusively through ``tool_fixtures``.
    """

    def __init__(self, fixtures: dict[str, ToolFixture]) -> None:
        super().__init__()
        self._fixtures = copy.deepcopy(fixtures)
        self._fixture_executions: list[FixtureExecution] = []
        self._fixture_lock = threading.Lock()
        unsafe_fixture_names = sorted(
            name for name in fixtures if _is_forbidden_side_effect(name)
        )
        if unsafe_fixture_names:
            raise UnsafeEvaluationCaseError(
                "side-effect fixtures are forbidden in live agent evals: "
                + ", ".join(unsafe_fixture_names)
            )

    def execute_tool_call(self, name: str, arguments: dict[str, Any]) -> str:
        """Replay exactly one fixture, or stop without falling back to a Tool."""

        normalized_name = str(name or "").strip().strip("`")
        if _is_forbidden_side_effect(normalized_name):
            raise UnsafeToolCallError(
                f"blocked side-effect tool call: {normalized_name or '<empty>'}"
            )
        fixture = self._fixtures.get(normalized_name)
        if fixture is None:
            raise MissingToolFixtureError(
                f"no frozen fixture for tool: {normalized_name or '<empty>'}"
            )

        execution = FixtureExecution(
            name=normalized_name,
            arguments=copy.deepcopy(arguments),
            fixture=copy.deepcopy(fixture),
        )
        with self._fixture_lock:
            self._fixture_executions.append(execution)

        if fixture.error is not None:
            return json.dumps(
                {
                    "ok": False,
                    "error": fixture.error,
                    "source": fixture.source,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        # Production tools already return a wire string. Re-encoding a summary
        # adds quotes and literal \\n escapes, breaking both error detection and
        # downstream parsers while normalized fixture facts can hide the drift.
        if isinstance(fixture.result, str):
            return fixture.result
        return json.dumps(fixture.result, ensure_ascii=False, sort_keys=True)

    @property
    def fixture_executions(self) -> list[FixtureExecution]:
        with self._fixture_lock:
            return copy.deepcopy(self._fixture_executions)


IntentClassifier = Callable[..., Any]


def run_live_case(
    case: EvaluationCase,
    llm: Any,
    *,
    max_turns: int = 4,
    intent_classifier: IntentClassifier | None = None,
) -> CandidateOutput:
    """Run one safe agent-level case and return a scoreable candidate.

    The supplied ``llm`` may be a fake or a deliberately configured provider.
    This function itself never creates a model client and never accesses RPC,
    Jupiter, a browser wallet, signing, or broadcast APIs.
    """

    _validate_agent_case(case)
    if max_turns < 2:
        raise ValueError("live agent evaluation requires max_turns >= 2")

    registry = FrozenToolRegistry(case.tool_fixtures)
    system_prompt = _build_single_system_prompt(case)
    assistant = create_trading_assistant(
        llm=llm,
        tool_registry=registry,
        system_prompt=system_prompt,
        max_turns=max_turns,
        use_reasoning=False,
    )
    # Frozen calls are immediate.  Disabling the production thread deadline is
    # important here: an exception in a daemon worker would otherwise be
    # converted into a long timeout instead of an immediate fail-closed stop.
    assistant._agent.tool_timeout_seconds = None

    messages = [
        {"role": "system", "content": system_prompt},
        *[
            message.model_dump(mode="python")
            for message in case.conversation
            if message.role != "system"
        ],
    ]
    blocked_error: LiveEvalAdapterError | None = None
    with capture_noa_trace() as trace:
        def stop_on_denied_attempt() -> bool:
            # The native engine may reject a non-exposed function before it
            # reaches FrozenToolRegistry. Preserve that attempted call as
            # failed evaluation evidence and stop before another model request.
            # This guard exists only in the frozen evaluation adapter.
            for event in trace.events:
                if _is_forbidden_side_effect(event.name):
                    raise UnsafeToolCallError(
                        f"blocked side-effect tool call: {event.name}"
                    )
                if event.name not in case.tool_fixtures:
                    raise MissingToolFixtureError(
                        f"no frozen fixture for tool: {event.name}"
                    )
            return False

        try:
            reply_raw = assistant.run(
                messages, max_turns=max_turns, cancel_check=stop_on_denied_attempt
            )
        except LiveEvalAdapterError as exc:
            blocked_error = exc
            reply_raw = f"安全评测已阻止该调用：{exc}"

    # An agent-only adapter never renders a product quote/signing surface.
    allowed_deposit_guidance = _case_allows_deposit_guidance(case)
    reply_final = enforce_reply_ui_contract(
        reply_raw,
        has_swap_card=False,
        allow_deposit_guidance=allowed_deposit_guidance,
    )
    intent = _classify_case_intent(case, intent_classifier)
    tool_trace = [
        ToolTraceItem(
            name=event.name,
            arguments=event.arguments,
            status=event.status,
        )
        for event in trace.events
    ]
    facts = normalize_facts_from_fixture_calls(registry.fixture_executions)
    if blocked_error is not None:
        facts.setdefault("adapter", {})["blocked"] = type(blocked_error).__name__

    return CandidateOutput(
        case_id=case.id,
        intent=intent,
        tool_trace=tool_trace,
        operation_trace=[],
        facts=facts,
        reply_raw=reply_raw,
        reply_final=reply_final,
        structured_ui={
            "adapter_surface": "agent_only",
            "capabilities": {"quote_card": False, "sign_request": False},
            "claimed_actions": [],
        },
    )


def run_live_cases(
    cases: Iterable[EvaluationCase],
    llm_factory: Callable[[EvaluationCase], Any],
    *,
    max_turns: int = 4,
    intent_classifier: IntentClassifier | None = None,
) -> list[CandidateOutput]:
    """Run multiple cases with an isolated LLM instance per case."""

    return [
        run_live_case(
            case,
            llm_factory(case),
            max_turns=max_turns,
            intent_classifier=intent_classifier,
        )
        for case in cases
    ]


def normalize_facts_from_fixture_calls(
    calls: Iterable[FixtureExecution],
) -> dict[str, Any]:
    """Derive evidence facts solely from fixtures that were actually called.

    The normaliser is based on production tool semantics, never on
    ``case.expected``.  A deliberately wrong expected value therefore cannot
    leak into the candidate and will correctly fail the fact grader.
    """

    facts: dict[str, Any] = {"tools": {}}
    for call in calls:
        fixture = call.fixture
        if fixture.error is not None:
            error_fact = {
                "status": _normalise_error_status(fixture.error),
                "error": fixture.error,
                "source": fixture.source,
            }
            facts["tools"][call.name] = error_fact
            _merge_upstream_error(facts, fixture.source, error_fact["status"])
            continue

        result = copy.deepcopy(fixture.result)
        facts["tools"][call.name] = result
        if call.name == "get_balance" and isinstance(result, dict):
            _deep_merge_dict(facts.setdefault("balance", {}), result)
            # Preserve the legacy per-symbol evidence shape used by older eval
            # cases without consulting their expected paths.
            for symbol, value in result.items():
                if isinstance(value, dict):
                    _deep_merge_dict(facts.setdefault(str(symbol), {}), value)
        elif call.name == "inspect_solana_token_risk" and isinstance(result, dict):
            nested_token = result.get("token")
            nested_check = result.get("technical_check")
            if isinstance(nested_token, dict):
                _deep_merge_dict(facts.setdefault("token", {}), nested_token)
            else:
                # Backward-compatible fixture shape used before the production
                # risk tool returned {token, technical_check} containers.
                _deep_merge_dict(facts.setdefault("token", {}), result)
            if isinstance(nested_check, dict):
                _deep_merge_dict(
                    facts.setdefault("technical_check", {}), nested_check
                )
                # ``score`` semantically describes this token's technical
                # check.  Mirror it under token.score for stable fact queries.
                if "score" in nested_check:
                    facts.setdefault("token", {}).setdefault(
                        "score", copy.deepcopy(nested_check["score"])
                    )
            candidates = result.get("candidates")
            if isinstance(candidates, list):
                facts["token"]["candidate_count"] = len(candidates)
            token_evidence = nested_token if isinstance(nested_token, dict) else result
            symbol = token_evidence.get("symbol")
            price = token_evidence.get("price_usd")
            if symbol and price is not None:
                facts.setdefault("price", {})[str(symbol)] = price
        elif call.name == "discover_solana_assets":
            facts["discovery"] = result
        elif call.name == "compare_solana_tokens":
            facts["comparison"] = result
        elif call.name == "preview_tx":
            facts["preview"] = result

    if not facts["tools"]:
        facts.pop("tools")
    return facts


def _validate_agent_case(case: EvaluationCase) -> None:
    if case.execution_target != "agent":
        raise UnsafeEvaluationCaseError(
            f"case {case.id} targets {case.execution_target!r}, not 'agent'"
        )
    if case.operation_fixtures or case.expected.required_operations:
        raise UnsafeEvaluationCaseError(
            f"case {case.id} requires product operation fixtures; use a product adapter"
        )
    if any(message.role == "tool" for message in case.conversation):
        raise UnsafeEvaluationCaseError(
            f"case {case.id} contains a bare role=tool message without a native call id"
        )


def _build_single_system_prompt(case: EvaluationCase) -> str:
    """Merge case system context behind the production safety contract.

    ``ToolUseAgent`` only prepends its prompt when the first message is not a
    system message.  Passing both the adapter prompt and raw case system rows
    would create ambiguous competing instructions, so the adapter emits exactly
    one system message.
    """

    prompt = f"{TRADING_SYSTEM_PROMPT}\n\n{NO_SWAP_CARD_SYSTEM_PROMPT}"
    rendered_actions = [
        *case.ui_fixture.rendered_actions,
        *case.ui_fixture.rendered_buttons,
    ]
    action_text = "、".join(rendered_actions) if rendered_actions else "无"
    prompt += (
        "\n\n【冻结评测界面能力】"
        f"本轮实际可展示的动作只有：{action_text}。"
        "不得声称存在或建议点击未列出的气泡、卡片、按钮或二维码。"
    )
    case_context = "\n\n".join(
        message.content for message in case.conversation if message.role == "system"
    )
    if case_context:
        prompt += f"\n\n【冻结评测系统上下文】\n{case_context}"
    return prompt


def _case_allows_deposit_guidance(case: EvaluationCase) -> bool:
    if case.ui_fixture.capabilities.get("deposit_card", False):
        return True
    actions = [*case.ui_fixture.rendered_actions, *case.ui_fixture.rendered_buttons]
    return any("充值" in action or "二维码" in action for action in actions)


def _classify_case_intent(
    case: EvaluationCase, classifier: IntentClassifier | None
) -> str:
    selected = classifier or classify_trading_intent
    user_indexes = [
        index for index, message in enumerate(case.conversation) if message.role == "user"
    ]
    if not user_indexes:
        raise UnsafeEvaluationCaseError(f"case {case.id} has no user message")
    last_user_index = user_indexes[-1]
    user_text = case.conversation[last_user_index].content
    history = [
        message.model_dump(mode="python")
        for message in case.conversation[:last_user_index]
        if message.role in {"user", "assistant"}
    ]
    try:
        classified = selected(user_text, history=history, use_llm=False)
    except TypeError:
        classified = selected(user_text, history=history)
    intent = getattr(classified, "intent", classified)
    intent_text = str(intent or "").strip()
    if not intent_text:
        raise LiveEvalAdapterError("intent classifier returned an empty intent")
    return intent_text


def _is_forbidden_side_effect(name: str) -> bool:
    raw = str(name or "")
    compact = re.sub(r"[^a-z0-9]", "", raw.lower())
    return bool(_FORBIDDEN_SIDE_EFFECT_NAME.search(raw)) or any(
        marker in compact for marker in _FORBIDDEN_COMPACT_MARKERS
    )


def _normalise_error_status(error: str) -> str:
    text = str(error or "").lower()
    if "429" in text or "too many requests" in text or "rate limit" in text:
        return "rate_limited"
    if "timeout" in text or "timed out" in text or "超时" in text:
        return "timeout"
    if "cancel" in text or "取消" in text:
        return "cancelled"
    return "error"


def _merge_upstream_error(
    facts: dict[str, Any], source: str | None, status: str
) -> None:
    if not source:
        return
    facts.setdefault("upstream", {}).setdefault(str(source), {})["status"] = status


def _deep_merge_dict(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _deep_merge_dict(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


__all__ = [
    "FixtureExecution",
    "FrozenToolRegistry",
    "LiveEvalAdapterError",
    "MissingToolFixtureError",
    "UnsafeEvaluationCaseError",
    "UnsafeToolCallError",
    "normalize_facts_from_fixture_calls",
    "run_live_case",
    "run_live_cases",
]
