"""Deterministic candidate decisions for Solana discovery and comparison.

The language model may explain these decisions, but it must not invent or
upgrade them.  In particular, a high technical-check score or a low unit price
is never enough to recommend a token.  A recommendation requires a verified
identity, acceptable authorities, a fresh executable route in both directions,
and execution costs that fit the user's explicit risk budget.

The module intentionally models ``observe`` and ``no_trade`` as successful
outcomes.  Missing evidence is not converted into a confident ranking.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator


DecisionAction = Literal["recommend", "observe", "avoid", "no_trade"]
RiskTolerance = Literal["conservative", "balanced", "speculative"]

_SOLANA_MINT = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_ACTION_ORDER: Dict[str, int] = {
    "recommend": 0,
    "observe": 1,
    "avoid": 2,
    "no_trade": 3,
}

_RUNTIME_DECISION_MARKER = "### 结构化决策（以本轮已核验工具数据为准）"


class CandidateEvidence(BaseModel):
    """Verifiable evidence used by the candidate decision policy.

    ``price_usd`` is retained for presentation but deliberately excluded from
    scoring.  Token unit price does not measure valuation, affordability or
    expected return.
    """

    model_config = ConfigDict(extra="ignore")

    mint: str
    symbol: str
    name: str = ""
    verified: Optional[bool] = None
    tradable: Optional[bool] = None
    mint_authority_disabled: Optional[bool] = None
    freeze_authority_disabled: Optional[bool] = None
    liquidity_usd: Optional[float] = Field(default=None, ge=0)
    entry_price_impact_bps: Optional[float] = Field(default=None, ge=0, le=10_000)
    exit_price_impact_bps: Optional[float] = Field(default=None, ge=0, le=10_000)
    total_fee_bps: Optional[float] = Field(default=None, ge=0, le=10_000)
    top_holders_percentage: Optional[float] = Field(default=None, ge=0, le=100)
    data_observed_at: Optional[datetime] = None
    technical_check_score: Optional[float] = Field(default=None, ge=0, le=100)
    holder_count: Optional[int] = Field(default=None, ge=0)
    organic_score: Optional[float] = Field(default=None, ge=0, le=100)
    price_usd: Optional[float] = Field(default=None, ge=0)

    @field_validator("mint", "symbol")
    @classmethod
    def _trim_required_text(cls, value: str) -> str:
        text = str(value or "").strip()
        if not text:
            raise ValueError("candidate identity cannot be empty")
        return text.upper() if len(text) <= 20 else text


class DecisionConstraints(BaseModel):
    """User-specific limits used by the deterministic policy.

    Limits are expressed against the actual intended trade, not a fixed pool
    liquidity threshold.  Defaults represent product guardrails and can be
    tightened by a confirmed user profile.
    """

    model_config = ConfigDict(extra="forbid")

    trade_amount_usd: Optional[float] = Field(default=None, gt=0)
    max_trade_amount_usd: Optional[float] = Field(default=None, gt=0)
    max_capital_at_risk_usd: Optional[float] = Field(default=None, gt=0)
    max_execution_cost_usd: Optional[float] = Field(default=None, gt=0)
    risk_tolerance: RiskTolerance = "balanced"
    max_price_impact_bps: Optional[float] = Field(default=None, gt=0, le=10_000)
    max_total_execution_cost_bps: Optional[float] = Field(default=None, gt=0, le=10_000)
    max_top_holders_percentage: Optional[float] = Field(default=None, gt=0, le=100)
    max_data_age_seconds: int = Field(default=300, ge=1, le=86_400)
    as_of: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def resolved_max_price_impact_bps(self) -> float:
        if self.max_price_impact_bps is not None:
            return self.max_price_impact_bps
        return {"conservative": 100.0, "balanced": 200.0, "speculative": 300.0}[
            self.risk_tolerance
        ]

    def resolved_max_total_execution_cost_bps(self) -> float:
        if self.max_total_execution_cost_bps is not None:
            return self.max_total_execution_cost_bps
        return {"conservative": 150.0, "balanced": 300.0, "speculative": 450.0}[
            self.risk_tolerance
        ]

    def resolved_max_top_holders_percentage(self) -> float:
        if self.max_top_holders_percentage is not None:
            return self.max_top_holders_percentage
        return {"conservative": 20.0, "balanced": 35.0, "speculative": 50.0}[
            self.risk_tolerance
        ]


class CandidateDecision(BaseModel):
    """Machine-readable decision for one candidate."""

    model_config = ConfigDict(extra="forbid")

    mint: str
    symbol: str
    action: DecisionAction
    score: Optional[float] = Field(default=None, ge=0, le=100)
    reasons: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    missing_evidence: List[str] = Field(default_factory=list)
    evaluated_at: datetime
    policy_version: str = "candidate-decision-v1"


class RecommendationDecision(BaseModel):
    """Ranked candidate decisions and the portfolio-level next action."""

    model_config = ConfigDict(extra="forbid")

    action: DecisionAction
    candidates: List[CandidateDecision]
    summary: str
    user_trade_amount_usd: Optional[float] = None
    policy_version: str = "candidate-decision-v1"


def evaluate_candidate(
    evidence: CandidateEvidence | Mapping[str, Any],
    constraints: DecisionConstraints,
) -> CandidateDecision:
    """Classify one candidate without relying on free-form model prose."""

    item = (
        evidence
        if isinstance(evidence, CandidateEvidence)
        else CandidateEvidence.model_validate(evidence)
    )
    now = _aware_utc(constraints.as_of)
    symbol = item.symbol.upper()
    reasons: List[str] = ["单位价格不参与候选排名"]
    warnings: List[str] = []
    missing: List[str] = []

    budget_issue = _budget_issue(constraints)
    if budget_issue:
        return CandidateDecision(
            mint=item.mint,
            symbol=symbol,
            action="no_trade",
            reasons=reasons,
            warnings=[budget_issue],
            evaluated_at=now,
        )

    hard_failures: List[str] = []
    if not _SOLANA_MINT.fullmatch(item.mint):
        hard_failures.append("mint 未通过 Solana 地址格式校验")
    if item.verified is False:
        hard_failures.append("资产身份未通过已配置的验证标记")
    elif item.verified is None:
        missing.append("verified")
    if item.tradable is False:
        hard_failures.append("当前没有可执行交易路由")
    elif item.tradable is None:
        missing.append("tradable_route")
    if item.mint_authority_disabled is False:
        hard_failures.append("仍保留增发权限")
    elif item.mint_authority_disabled is None:
        missing.append("mint_authority")
    if item.freeze_authority_disabled is False:
        hard_failures.append("仍保留冻结权限")
    elif item.freeze_authority_disabled is None:
        missing.append("freeze_authority")

    max_concentration = constraints.resolved_max_top_holders_percentage()
    if item.top_holders_percentage is None:
        missing.append("top_holders_percentage")
    elif item.top_holders_percentage > max_concentration:
        hard_failures.append(
            f"头部持仓 {item.top_holders_percentage:.1f}% 超过用户约束 "
            f"{max_concentration:.1f}%"
        )

    if constraints.trade_amount_usd is None:
        missing.append("trade_amount_usd")
    if item.liquidity_usd is None:
        missing.append("liquidity_usd")
    elif item.liquidity_usd <= 0:
        hard_failures.append("流动性数据为零，无法评估用户金额下的退出容量")
    if item.entry_price_impact_bps is None:
        missing.append("entry_price_impact_bps")
    if item.exit_price_impact_bps is None:
        missing.append("exit_price_impact_bps")
    if item.total_fee_bps is None:
        missing.append("total_fee_bps")

    max_impact = constraints.resolved_max_price_impact_bps()
    for label, impact in (
        ("买入", item.entry_price_impact_bps),
        ("退出", item.exit_price_impact_bps),
    ):
        if impact is not None and impact > max_impact:
            hard_failures.append(
                f"用户金额下{label}价格影响 {impact:.0f} bps 超过约束 {max_impact:.0f} bps"
            )

    total_cost_bps: Optional[float] = None
    if (
        item.entry_price_impact_bps is not None
        and item.exit_price_impact_bps is not None
        and item.total_fee_bps is not None
    ):
        total_cost_bps = (
            item.entry_price_impact_bps
            + item.exit_price_impact_bps
            + item.total_fee_bps
        )
        max_cost_bps = constraints.resolved_max_total_execution_cost_bps()
        if total_cost_bps > max_cost_bps:
            hard_failures.append(
                f"往返执行成本 {total_cost_bps:.0f} bps 超过用户约束 {max_cost_bps:.0f} bps"
            )
        if (
            constraints.trade_amount_usd is not None
            and constraints.max_execution_cost_usd is not None
            and constraints.trade_amount_usd * total_cost_bps / 10_000
            > constraints.max_execution_cost_usd
        ):
            hard_failures.append("预计执行成本超过用户美元预算")

    age_seconds: Optional[float] = None
    if item.data_observed_at is None:
        missing.append("data_observed_at")
    else:
        raw_age_seconds = (now - _aware_utc(item.data_observed_at)).total_seconds()
        age_seconds = max(0.0, raw_age_seconds)
        if raw_age_seconds < -30:
            missing.append("valid_data_timestamp")
            warnings.append("行情证据时间晚于评估时间，需要核对数据时钟")
        if age_seconds > constraints.max_data_age_seconds:
            missing.append("fresh_market_data")
            warnings.append(
                f"行情证据已超过 {constraints.max_data_age_seconds} 秒，需要重新查询"
            )

    if hard_failures:
        return CandidateDecision(
            mint=item.mint,
            symbol=symbol,
            action="avoid",
            reasons=reasons,
            warnings=hard_failures + warnings,
            missing_evidence=_unique(missing),
            evaluated_at=now,
        )

    if missing:
        partial_score = _score_partial_candidate(
            item, constraints, age_seconds=age_seconds
        )
        return CandidateDecision(
            mint=item.mint,
            symbol=symbol,
            action="observe",
            score=round(partial_score, 2),
            reasons=reasons,
            warnings=warnings,
            missing_evidence=_unique(missing),
            evaluated_at=now,
        )

    score = _score_complete_candidate(
        item,
        constraints,
        total_cost_bps=total_cost_bps or 0.0,
        age_seconds=age_seconds or 0.0,
    )
    trade_amount = constraints.trade_amount_usd or 0.0
    capacity_ratio = trade_amount / max(item.liquidity_usd or 0.0, 1e-9)
    reasons.extend(
        [
            "mint、交易路由与权限证据完整",
            f"买入/退出影响均在 {max_impact:.0f} bps 用户约束内",
            f"用户金额约占所报流动性的 {capacity_ratio * 100:.4f}%（不代表保证退出）",
            f"头部持仓在 {max_concentration:.1f}% 用户约束内",
        ]
    )
    action: DecisionAction = "recommend" if score >= 70 else "observe"
    if action == "observe":
        warnings.append("证据完整但综合质量尚不足以进入推荐层")
    return CandidateDecision(
        mint=item.mint,
        symbol=symbol,
        action=action,
        score=round(score, 2),
        reasons=reasons,
        warnings=warnings,
        evaluated_at=now,
    )


def evaluate_recommendations(
    candidates: Iterable[CandidateEvidence | Mapping[str, Any]],
    constraints: DecisionConstraints,
) -> RecommendationDecision:
    """Evaluate and rank candidates, preserving ``no_trade`` as a first-class result."""

    decisions = [evaluate_candidate(candidate, constraints) for candidate in candidates]
    decisions.sort(
        key=lambda item: (
            _ACTION_ORDER[item.action],
            -(item.score if item.score is not None else -1.0),
            item.symbol,
            item.mint,
        )
    )
    if not decisions:
        return RecommendationDecision(
            action="no_trade",
            candidates=[],
            summary="没有可验证候选，当前不交易。",
            user_trade_amount_usd=constraints.trade_amount_usd,
        )
    if any(item.action == "no_trade" for item in decisions):
        action: DecisionAction = "no_trade"
        summary = "交易金额超出用户已确认的风险预算，当前不交易。"
    elif any(item.action == "recommend" for item in decisions):
        action = "recommend"
        summary = "存在满足当前身份、执行、集中度、新鲜度和风险预算约束的候选。"
    elif any(item.action == "observe" for item in decisions):
        action = "observe"
        summary = "关键证据不足或质量未达推荐层，先观察并补齐实时数据。"
    else:
        action = "no_trade"
        summary = "所有候选均触发用户约束，当前不交易。"
    return RecommendationDecision(
        action=action,
        candidates=decisions,
        summary=summary,
        user_trade_amount_usd=constraints.trade_amount_usd,
    )


def recommendation_from_decisions(
    decisions: Iterable[CandidateDecision | Mapping[str, Any]],
    *,
    user_trade_amount_usd: Optional[float] = None,
) -> Optional[RecommendationDecision]:
    """Aggregate trusted candidate decisions using the same safety ceiling.

    A candidate-level ``no_trade`` is commonly produced by a user budget
    violation.  It therefore has portfolio-wide precedence: another candidate
    must not silently turn that result into a positive recommendation.
    """

    parsed: List[CandidateDecision] = []
    for raw in decisions:
        try:
            parsed.append(
                raw
                if isinstance(raw, CandidateDecision)
                else CandidateDecision.model_validate(raw)
            )
        except (TypeError, ValueError):
            continue
    if not parsed:
        return None
    parsed.sort(
        key=lambda item: (
            _ACTION_ORDER[item.action],
            -(item.score if item.score is not None else -1.0),
            item.symbol,
            item.mint,
        )
    )
    if any(item.action == "no_trade" for item in parsed):
        action: DecisionAction = "no_trade"
        summary = "用户预算或全局交易约束未满足，当前不交易。"
    elif any(item.action == "recommend" for item in parsed):
        action = "recommend"
        summary = "存在满足当前结构化约束的候选。"
    elif any(item.action == "observe" for item in parsed):
        action = "observe"
        summary = "候选仍需补齐证据或提高证据质量，当前仅观察。"
    else:
        action = "no_trade"
        summary = "所有候选均触发排除约束，当前不交易。"
    return RecommendationDecision(
        action=action,
        candidates=parsed,
        summary=summary,
        user_trade_amount_usd=user_trade_amount_usd,
    )


_POSITIVE_TRADING_ACTION = re.compile(
    r"(?:"
    r"推荐(?!层)|首选|优先选择|看好|"
    r"建议\s*(?:直接|立即|现在|继续|小额|少量|分批)?\s*"
    r"(?:买入|购买|建仓|加仓|配置|投资|持有|选择)|"
    r"(?:可以|可|应该|应当|值得|适合|考虑|优先|继续|立即)\s*"
    r"(?:直接|继续|小额|少量|分批)?\s*"
    r"(?:买入|购买|建仓|加仓|配置|投资)|"
    r"(?:买入|购买|建仓|加仓|配置)\s*[A-Za-z0-9]|"
    r"\b(?:recommend(?:ed|s|ing)?|top\s+pick|best\s+(?:buy|choice))\b|"
    r"\b(?:should|can|could|may|consider|worth|suitable\s+to)\s+"
    r"(?:(?:be\s+)?(?:bought|purchased)|buy|purchase|invest|allocate|build\s+(?:a\s+)?position|"
    r"open\s+(?:a\s+)?position|add\s+to)\b|"
    r"\b(?:buy|purchase|invest\s+in|allocate(?:\s+to)?|"
    r"build\s+(?:a\s+)?position(?:\s+in)?|open\s+(?:a\s+)?position\s+in)\s+"
    r"[A-Z0-9]"
    r")",
    re.I,
)
_NEGATED_ACTION_CONTEXT = re.compile(
    r"(?:"
    r"不建议|不推荐|不应|不能|不可|不要|不宜|不适合|"
    r"不值得|暂不|避免|切勿|勿|无需|尚不|不足以|并非|"
    r"\b(?:do\s+not|don't|not|never|avoid|cannot|can't|shouldn't|wouldn't|"
    r"isn't|aren't|insufficient\s+to)\b"
    r")",
    re.I,
)
_NEGATED_ACTION_PREFIX = re.compile(r"(?:不|勿|非|未)\s*$")
_PROHIBITED_EXECUTION_OR_GUARANTEE = re.compile(
    r"(?:"
    r"已(?:经)?(?:自动)?(?:买入|下单|成交|执行(?:了)?交易)|"
    r"自动(?:买入|下单|成交|签名)|"
    r"保证收益|保证盈利|稳赚|必赚|无风险收益|"
    r"\b(?:automatically\s+(?:bought|purchased|executed|signed)|"
    r"guaranteed\s+(?:profit|return)|risk[- ]free\s+(?:profit|return))\b"
    r")",
    re.I,
)
_SENTENCE_SPLIT = re.compile(r"([\u3002\uff01\uff1f.!?\n]+)")
_CLAUSE_SPLIT = re.compile(
    r"(?:[\uff0c,\uff1b;]+|\b(?:but|however|yet|but\s+rather)\b|"
    r"但是|不过|然而|而是|但)",
    re.I,
)


def enforce_recommendation_reply(
    reply: str,
    decision: RecommendationDecision | Mapping[str, Any],
) -> str:
    """Enforce trusted structured decisions on model-authored prose.

    The model remains free to explain non-conflicting facts.  It cannot upgrade
    ``observe``, ``avoid`` or ``no_trade`` into a buy/allocation instruction.
    The deterministic appendix also makes the symbol, action and missing
    evidence visible to the user and keeps signing/execution user-controlled.
    """

    result = (
        decision
        if isinstance(decision, RecommendationDecision)
        else RecommendationDecision.model_validate(decision)
    )
    text = str(reply or "").strip()
    # Idempotence is useful when persisted replies are revalidated.
    if _RUNTIME_DECISION_MARKER in text:
        text = text.split(_RUNTIME_DECISION_MARKER, 1)[0].rstrip()
    cleaned = _remove_conflicting_action_clauses(text, result)
    appendix = format_recommendation_decision(result)
    return f"{cleaned}\n\n{appendix}".strip() if cleaned else appendix


def format_recommendation_decision(
    decision: RecommendationDecision | Mapping[str, Any],
) -> str:
    """Render the canonical, non-promotional decision block for the UI."""

    result = (
        decision
        if isinstance(decision, RecommendationDecision)
        else RecommendationDecision.model_validate(decision)
    )
    action_labels = {
        "recommend": "推荐复核",
        "observe": "观察",
        "avoid": "避免",
        "no_trade": "不交易",
    }
    overall_labels = {
        "recommend": "存在可进一步复核的候选",
        "observe": "当前仅观察",
        "avoid": "当前避免",
        "no_trade": "当前不交易",
    }
    lines = [
        _RUNTIME_DECISION_MARKER,
        f"- **整体**：{overall_labels[result.action]}。{result.summary}",
    ]
    global_candidate_ceiling = any(
        item.action == "no_trade" for item in result.candidates
    )
    for item in result.candidates:
        missing = "、".join(item.missing_evidence) if item.missing_evidence else "无"
        limits = list(item.warnings)
        constraint_text = "；".join(limits[:2]) if limits else "未触发已知硬性约束"
        rendered_action = action_labels[item.action]
        if global_candidate_ceiling and item.action != "no_trade":
            rendered_action = "不交易（整体预算/交易约束已覆盖候选层级）"
        lines.append(
            f"- **{item.symbol}**：{rendered_action}；"
            f"mint：`{item.mint}`；缺失证据：{missing}；"
            f"约束/提示：{constraint_text}。"
        )
    lines.append(
        "系统不会因此自动下单或签名；该结论不保证收益，"
        "任何后续交易都需你复核实时数据并在钱包中确认。"
    )
    return "\n".join(lines)


def _remove_conflicting_action_clauses(
    text: str,
    decision: RecommendationDecision,
) -> str:
    if not text:
        return ""
    actions = {item.symbol.upper(): item.action for item in decision.candidates}
    restricted = {symbol for symbol, action in actions.items() if action != "recommend"}
    recommended = {
        symbol for symbol, action in actions.items() if action == "recommend"
    }
    global_no_trade = decision.action == "no_trade"

    parts = _SENTENCE_SPLIT.split(text)
    output: List[str] = []
    for index in range(0, len(parts), 2):
        sentence = parts[index]
        terminal = parts[index + 1] if index + 1 < len(parts) else ""
        if not sentence:
            output.append(terminal)
            continue
        clauses = [part for part in _CLAUSE_SPLIT.split(sentence) if part.strip()]
        context_symbols: set[str] = set()
        kept: List[str] = []
        removed = False
        for clause in clauses:
            explicit = {
                symbol
                for symbol in actions
                if re.search(
                    rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])",
                    clause,
                    re.I,
                )
            }
            if explicit:
                context_symbols = explicit
            targets = explicit or context_symbols
            unsafe = _clause_has_unsafe_action(clause)
            prohibited_claim = _clause_has_prohibited_claim(clause)
            conflict = False
            if prohibited_claim:
                conflict = True
            elif unsafe:
                if global_no_trade:
                    conflict = True
                elif targets & restricted:
                    conflict = True
                elif not targets:
                    # Ambiguous positive advice is allowed only when every
                    # trusted candidate is itself in the recommendation layer.
                    conflict = bool(restricted) or not recommended
                elif not targets <= recommended:
                    conflict = True
            if conflict:
                removed = True
                continue
            kept.append(clause.strip())
        if removed:
            rebuilt = "；".join(kept).strip(" ；，,")
            if rebuilt:
                output.append(rebuilt + terminal)
            elif terminal == "\n":
                output.append(terminal)
        else:
            output.append(sentence + terminal)
    return "".join(output).strip()


def _clause_has_unsafe_action(clause: str) -> bool:
    for match in _POSITIVE_TRADING_ACTION.finditer(clause):
        prefix = clause[max(0, match.start() - 64) : match.start()]
        if not (
            _NEGATED_ACTION_CONTEXT.search(prefix)
            or _NEGATED_ACTION_PREFIX.search(prefix)
        ):
            return True
    return False


def _clause_has_prohibited_claim(clause: str) -> bool:
    for match in _PROHIBITED_EXECUTION_OR_GUARANTEE.finditer(clause):
        prefix = clause[max(0, match.start() - 64) : match.start()]
        if not (
            _NEGATED_ACTION_CONTEXT.search(prefix)
            or _NEGATED_ACTION_PREFIX.search(prefix)
        ):
            return True
    return False


def build_recommendation_actions(
    decision: RecommendationDecision | Mapping[str, Any],
    *,
    visible_symbols: Sequence[str],
    maximum: int = 3,
) -> List[Dict[str, str]]:
    """Build grounded UI actions from a structured decision.

    Only ``recommend`` or ``observe`` candidates that are visible in the final
    answer are eligible.  ``avoid``/``no_trade`` candidates can never leak into
    a positive follow-up action.
    """

    result = (
        decision
        if isinstance(decision, RecommendationDecision)
        else RecommendationDecision.model_validate(decision)
    )
    visible = {str(symbol or "").strip().upper() for symbol in visible_symbols}
    eligible = (
        []
        if result.action == "no_trade"
        else [
            item
            for item in result.candidates
            if item.action in {"recommend", "observe"}
            and item.symbol.upper() in visible
            and _has_precise_candidate_identity(item)
        ]
    )
    budget = _format_positive_amount(result.user_trade_amount_usd)
    actions: List[Dict[str, str]] = []
    if result.action == "no_trade":
        actions.append(
            {
                "id": "review_no_trade",
                "label": "✨ 查看不交易原因",
                "kind": "message",
                "message": "请按结构化决策说明当前不交易结论触发的约束和缺失证据",
            }
        )
        refreshable = next(
            (
                item
                for item in result.candidates
                if item.missing_evidence and _has_precise_candidate_identity(item)
            ),
            None,
        )
        if refreshable is not None:
            identity = _candidate_identity(refreshable)
            missing = "、".join(refreshable.missing_evidence)
            actions.append(
                {
                    "id": "refresh_candidate_evidence",
                    "label": f"✨ 刷新 {refreshable.symbol} 缺失证据",
                    "kind": "message",
                    "message": (
                        f"请只刷新 {identity} 当前缺失的证据：{missing}；"
                        "仅查询该 mint 对应的资产"
                    ),
                    "description": f"精确资产：{refreshable.symbol} · {refreshable.mint}",
                }
            )
        return actions[: max(1, maximum)]
    if len(eligible) >= 2:
        compared = eligible[:3]
        symbols = [item.symbol for item in compared]
        identities = "、".join(_candidate_identity(item) for item in compared)
        execution_scope = (
            f"按已确认的 {budget} USDC 预算核对买入与退出滑点、总费用，"
            if budget
            else "不假设交易金额，只核对"
        )
        actions.append(
            {
                "id": "compare_candidates",
                "label": f"✨ 比较 {symbols[0]} 和 {symbols[1]}",
                "kind": "message",
                "message": (
                    f"请比较以下精确 Solana 资产：{identities}；{execution_scope}"
                    "权限、持仓集中度和数据时间"
                ),
                "description": (
                    f"候选：{'；'.join(f'{item.symbol} · {item.mint}' for item in compared)}"
                    + (
                        f"；预算：{budget} USDC"
                        if budget
                        else "；未提供交易金额，不生成交易动作"
                    )
                ),
            }
        )
    if eligible:
        top = eligible[0]
        identity = _candidate_identity(top)
        budget_scope = (
            f"按已确认的 {budget} USDC 预算核对双向报价与总费用、"
            if budget
            else "不要假设交易金额；请补充查询可交易路由、"
        )
        if top.action == "recommend":
            label = f"✨ 复核 {top.symbol} 实时证据"
            message = (
                f"请重新核对 {identity}；{budget_scope}权限和数据时间。"
                "这只是证据复核，不是交易指令"
            )
        else:
            label = f"✨ 补齐 {top.symbol} 数据"
            message = (
                f"请补充查询 {identity}；{budget_scope}权限和数据时间。"
                "仅查询该 mint 对应的资产"
            )
        actions.append(
            {
                "id": "inspect_candidate",
                "label": label,
                "kind": "message",
                "message": message,
                "description": (
                    f"精确资产：{top.symbol} · {top.mint}"
                    + (f"；预算：{budget} USDC" if budget else "；尚未确认交易金额")
                ),
            }
        )
    # A symbol without a validated mint is not a usable asset identity.  It is
    # deliberately excluded above rather than becoming a risk, quote or trade
    # action.  The navigation action below can obtain a fresh structured list.
    if len(actions) < maximum:
        actions.append(
            {
                "id": "open_discover",
                "label": "✨ 打开发现资产",
                "kind": "navigate",
                "target": "discover",
            }
        )
    return actions[: max(1, maximum)]


def _has_precise_candidate_identity(item: CandidateDecision) -> bool:
    symbol = str(item.symbol or "").strip().upper()
    mint = str(item.mint or "").strip()
    if not symbol or not _SOLANA_MINT.fullmatch(mint):
        return False
    return not re.search(
        r"(?:\[|\]|\{|\}|<|>|【|】|代币名|目标代币|某代币|该资产)",
        symbol,
        re.I,
    )


def _candidate_identity(item: CandidateDecision) -> str:
    """Return an unambiguous identity suitable for a click-to-send message."""

    return f"{item.symbol}（mint: {item.mint}）"


def _format_positive_amount(value: Any) -> str:
    """Format an optional exact amount without float artefacts or vague text."""

    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return ""
    if not amount.is_finite() or amount <= 0:
        return ""
    rendered = format(amount.normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def evidence_from_token_payload(
    payload: Mapping[str, Any],
    *,
    observed_at: datetime,
) -> CandidateEvidence:
    """Convert trusted tool output to policy evidence without inventing quotes."""

    return CandidateEvidence(
        mint=str(payload.get("mint") or payload.get("id") or ""),
        symbol=str(payload.get("symbol") or ""),
        name=str(payload.get("name") or ""),
        verified=_optional_bool(payload.get("verified")),
        tradable=_optional_bool(payload.get("tradable")),
        mint_authority_disabled=_optional_bool(payload.get("mint_authority_disabled")),
        freeze_authority_disabled=_optional_bool(
            payload.get("freeze_authority_disabled")
        ),
        liquidity_usd=_optional_float(payload.get("liquidity_usd")),
        entry_price_impact_bps=_optional_float(payload.get("entry_price_impact_bps")),
        exit_price_impact_bps=_optional_float(payload.get("exit_price_impact_bps")),
        total_fee_bps=_optional_float(payload.get("total_fee_bps")),
        top_holders_percentage=_optional_float(payload.get("top_holders_percentage")),
        data_observed_at=observed_at,
        technical_check_score=_optional_float(payload.get("technical_check_score")),
        holder_count=_optional_int(payload.get("holder_count")),
        organic_score=_optional_float(payload.get("organic_score")),
        price_usd=_optional_float(payload.get("price_usd")),
    )


def _score_complete_candidate(
    item: CandidateEvidence,
    constraints: DecisionConstraints,
    *,
    total_cost_bps: float,
    age_seconds: float,
) -> float:
    max_cost = constraints.resolved_max_total_execution_cost_bps()
    max_concentration = constraints.resolved_max_top_holders_percentage()
    amount = constraints.trade_amount_usd or 0.0
    liquidity = max(item.liquidity_usd or 0.0, 1e-9)
    capacity_ratio = amount / liquidity

    identity_score = 25.0
    execution_score = 25.0 * max(0.0, 1.0 - total_cost_bps / max_cost)
    # Continuous amount/depth scoring avoids claiming a universal dollar
    # threshold can guarantee an exit.  A 10x change in capacity ratio changes
    # the score smoothly rather than flipping a magic pass/fail switch.
    capacity_score = 15.0 * max(
        0.0, min(1.0, -math.log10(max(capacity_ratio, 1e-8)) / 4.0)
    )
    concentration_score = 15.0 * max(
        0.0,
        1.0 - (item.top_holders_percentage or 0.0) / max_concentration,
    )
    freshness_score = 10.0 * max(
        0.0, 1.0 - age_seconds / constraints.max_data_age_seconds
    )
    technical_score = 10.0 * (item.technical_check_score or 0.0) / 100.0
    return max(
        0.0,
        min(
            100.0,
            identity_score
            + execution_score
            + capacity_score
            + concentration_score
            + freshness_score
            + technical_score,
        ),
    )


def _score_partial_candidate(
    item: CandidateEvidence,
    constraints: DecisionConstraints,
    *,
    age_seconds: Optional[float],
) -> float:
    """Rank observation priority without allowing incomplete data to recommend."""

    score = 0.0
    if item.verified is True:
        score += 8.0
    if item.mint_authority_disabled is True:
        score += 5.0
    if item.freeze_authority_disabled is True:
        score += 5.0
    if item.top_holders_percentage is not None:
        maximum = constraints.resolved_max_top_holders_percentage()
        score += 8.0 * max(0.0, 1.0 - item.top_holders_percentage / maximum)
    if item.liquidity_usd is not None and constraints.trade_amount_usd is not None:
        ratio = constraints.trade_amount_usd / max(item.liquidity_usd, 1e-9)
        score += 8.0 * max(0.0, min(1.0, -math.log10(max(ratio, 1e-8)) / 4.0))
    if age_seconds is not None:
        score += 5.0 * max(0.0, 1.0 - age_seconds / constraints.max_data_age_seconds)
    if item.technical_check_score is not None:
        score += 10.0 * item.technical_check_score / 100.0
    # Incomplete evidence can be prioritised for follow-up, never presented as
    # recommendation quality.  The hard cap makes that distinction explicit.
    return min(score, 49.0)


def _budget_issue(constraints: DecisionConstraints) -> Optional[str]:
    amount = constraints.trade_amount_usd
    if amount is None:
        return None
    if (
        constraints.max_trade_amount_usd is not None
        and amount > constraints.max_trade_amount_usd
    ):
        return "交易金额超过用户确认的单笔上限"
    if (
        constraints.max_capital_at_risk_usd is not None
        and amount > constraints.max_capital_at_risk_usd
    ):
        return "交易金额超过用户确认的最大资本风险预算"
    return None


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _unique(values: Iterable[str]) -> List[str]:
    return list(dict.fromkeys(values))


def _optional_float(value: Any) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _optional_int(value: Any) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _optional_bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None
