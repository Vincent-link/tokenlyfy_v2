"""Consolidated chat output policy pipeline and live line-level stream filter.

Unifies the sequential safety/UI/evidence policy hooks previously scattered
across ``agent_chat.py`` into a single auditable pipeline with two entry points:

1. ``resolve_deterministic_tool_reply`` — runs immediately after a tool batch
   inside ``ToolUseAgent`` so deterministic evidence-bound replies (fee
   shortfall, authority evidence, Token-2022 transfer fee) short-circuit
   *before* spending an unnecessary final synthesis LLM call.
2. ``apply_output_policies`` — applies the full ordered post-processing
   pipeline and reports whether any policy mutated the raw model output so
   ``stream_mode`` telemetry stays honest.
3. ``LiveLineContractFilter`` — validates completed lines as provider tokens
   arrive so clean natural-language turns stream live to the client without
   ever flickering or leaking contract-violating UI claims.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, List, Optional, Tuple

import hello_agents.api.chat_ui.patterns as chat_ui_patterns
import hello_agents.api.trading_chat_ui as trading_chat_ui_module
import hello_agents.trading.authority_policy as trading_authority_policy_module
import hello_agents.trading.recommendation as trading_recommendation_module
import hello_agents.trading.response_policy as trading_response_policy_module
import hello_agents.trading.risk_evidence_policy as trading_risk_evidence_policy_module
import hello_agents.trading.token_claim_policy as trading_token_claim_policy_module
import hello_agents.trading.transfer_fee_policy as trading_transfer_fee_policy_module

_RENUMBERABLE_FEE_LINE = re.compile(
    r"^\s*\d+[.、)）]\s*(?:网络费|平台费|费用)[^\n]*$"
)
_NEXT_STEPS_HEADING = re.compile(
    r"^\s*(?:\*\*)?下一步你可以[：:]?(?:\*\*)?\s*$",
    re.I,
)


@dataclass(frozen=True)
class DeterministicPolicyMatch:
    policy_name: str
    reply: str


@dataclass(frozen=True)
class PolicyResult:
    reply: str
    modified: bool
    applied_policies: Tuple[str, ...]
    deterministic_policy: Optional[str] = None


def resolve_deterministic_tool_reply(
    message: str,
    tool_results: Iterable[dict[str, Any]],
) -> Optional[DeterministicPolicyMatch]:
    """Return an evidence-bound deterministic reply if tool outputs suffice.

    Precedence matches the historical post-processing order (last override
    wins): transfer_fee > authority_evidence > fee_shortfall.
    """
    rows = [row for row in tool_results if isinstance(row, dict)] if tool_results else []
    if not rows:
        return None

    transfer_fee_reply = trading_transfer_fee_policy_module.build_transfer_fee_reply(
        message, rows
    )
    if transfer_fee_reply is not None:
        return DeterministicPolicyMatch("transfer_fee", transfer_fee_reply)

    authority_reply = trading_authority_policy_module.build_authority_evidence_reply(
        message, rows
    )
    if authority_reply is not None:
        return DeterministicPolicyMatch("authority_evidence", authority_reply)

    fee_reply = trading_response_policy_module.build_fee_shortfall_reply(message, rows)
    if fee_reply is not None:
        return DeterministicPolicyMatch("fee_shortfall", fee_reply)

    return None


class LiveLineContractFilter:
    """Line-buffered safety gate for live ``answer_delta`` streaming.

    Releases completed lines immediately when they pass ``enforce_reply_ui_contract``
    without mutation and carry no multi-line rewrite hazard (such as inline
    action headings or renumberable fee bullets). Trailing newlines are held
    until the next verified non-empty line so the final ``reply`` always starts
    with ``emitted_text``.
    """

    def __init__(
        self,
        *,
        has_swap_card: bool,
        allow_deposit_guidance: bool,
        allow_trade_guidance: bool,
    ) -> None:
        self._has_swap_card = has_swap_card
        self._allow_deposit_guidance = allow_deposit_guidance
        self._allow_trade_guidance = allow_trade_guidance
        self._disabled = False
        self._has_non_empty_emitted = False
        self._pending_cr = False
        self._buffer = ""
        self._pending_sep = ""
        self._emitted_parts: List[str] = []

    @property
    def disabled(self) -> bool:
        return self._disabled

    @property
    def has_emitted(self) -> bool:
        return bool(self._emitted_parts)

    @property
    def emitted_text(self) -> str:
        return "".join(self._emitted_parts)

    def disable(self) -> None:
        """Freeze live emission (e.g. when tool evidence policies activate)."""
        self._disabled = True

    def _is_line_safe_to_stream(self, line: str) -> bool:
        if not self._has_non_empty_emitted and line != line.lstrip():
            return False
        if line != line.rstrip():
            return False
        if chat_ui_patterns._INLINE_ACTION_HEADING.fullmatch(line):
            return False
        if _RENUMBERABLE_FEE_LINE.match(line):
            return False
        if _NEXT_STEPS_HEADING.match(line):
            return False
        # Wrap the line inside sentinel lines so single-line `.strip()` cannot
        # disguise indentation differences or drop checks on interior lines.
        sentinel = f"NOA_SENTINEL_TOP\n{line}\nNOA_SENTINEL_BOTTOM"
        checked = trading_chat_ui_module.enforce_reply_ui_contract(
            sentinel,
            has_swap_card=self._has_swap_card,
            allow_deposit_guidance=self._allow_deposit_guidance,
            allow_trade_guidance=self._allow_trade_guidance,
        )
        return checked == sentinel

    def push(self, delta: str) -> str:
        if self._disabled or not delta:
            return ""
        if self._pending_cr:
            if delta.startswith("\n"):
                delta = delta[1:]
            self._buffer += "\n"
            self._pending_cr = False
        if delta.endswith("\r"):
            self._pending_cr = True
            delta = delta[:-1]
        normalized = delta.replace("\r\n", "\n").replace("\r", "\n")
        self._buffer += normalized
        ready: List[str] = []
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if not line.strip():
                if self._has_non_empty_emitted:
                    if line != "" or len(self._pending_sep) >= 2:
                        self._disabled = True
                        break
                    self._pending_sep += "\n"
                continue
            if not self._is_line_safe_to_stream(line):
                self._disabled = True
                break
            chunk = (self._pending_sep if self._has_non_empty_emitted else "") + line
            self._pending_sep = "\n"
            self._has_non_empty_emitted = True
            self._emitted_parts.append(chunk)
            ready.append(chunk)
        return "".join(ready)


def apply_output_policies(
    *,
    reply_raw: str,
    message: str,
    tool_results: Iterable[dict[str, Any]],
    structured_recommendation: Any,
    has_swap_card: bool,
    allow_deposit_guidance: bool,
    allow_trade_guidance: bool,
) -> PolicyResult:
    """Run the complete ordered output policy pipeline on a candidate reply."""
    baseline = str(reply_raw or "").strip()
    rows = [row for row in tool_results if isinstance(row, dict)] if tool_results else []
    applied: List[str] = []
    deterministic_policy: Optional[str] = None

    reply = baseline
    if structured_recommendation is not None:
        updated = trading_recommendation_module.enforce_recommendation_reply(
            reply,
            structured_recommendation,
        )
        if updated != reply:
            applied.append("recommendation_decision")
        reply = updated

    updated = trading_chat_ui_module.enforce_reply_ui_contract(
        reply,
        has_swap_card=has_swap_card,
        allow_deposit_guidance=allow_deposit_guidance,
        allow_trade_guidance=allow_trade_guidance,
    )
    if updated != reply:
        applied.append("ui_contract")
    reply = updated

    deterministic = resolve_deterministic_tool_reply(message, rows)
    if deterministic is not None:
        deterministic_policy = deterministic.policy_name
        if deterministic.reply != reply:
            applied.append(f"deterministic:{deterministic.policy_name}")
        reply = deterministic.reply

    for name, fn in (
        ("concentration_scope", trading_response_policy_module.enforce_concentration_scope),
        ("fee_field_meaning", trading_response_policy_module.enforce_fee_field_meaning),
        ("risk_evidence_summary", trading_risk_evidence_policy_module.enforce_risk_evidence_summary),
        ("token_claim_meaning", trading_token_claim_policy_module.enforce_token_claim_meaning),
    ):
        updated = fn(reply, rows)
        if updated != reply:
            applied.append(name)
        reply = updated

    return PolicyResult(
        reply=reply,
        modified=(reply != baseline),
        applied_policies=tuple(applied),
        deterministic_policy=deterministic_policy,
    )
