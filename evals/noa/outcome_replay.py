"""Deterministic, point-in-time outcome replay for Noa recommendations.

The runner is intentionally offline.  It reads one frozen JSON dataset, validates
that every decision could only see information available at that time, and
evaluates held-out recommendations against simple baselines after costs.  It
does not call a model, RPC, Jupiter, a wallet, or any network service.

The simulation is an expected-execution approximation rather than a claim
about future fills.  A target-weight change is filled with probability
``1 - failure_probability``; successful turnover pays fees and slippage while
failed turnover pays the recorded failure cost.  All assumptions are emitted
in the report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import fmean, stdev
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator


DISCLAIMER = (
    "历史样本外回放仅用于评估决策与执行流程；"
    "结果不代表或保证未来收益，真实成交还会受到市场变化、"
    "流动性、路由、网络和钱包状态影响。"
)

ReplayStrategy = Literal[
    "agent",
    "no_trade",
    "buy_and_hold",
    "periodic_dca",
    "fixed_risk",
]
BASELINE_STRATEGIES = (
    "no_trade",
    "buy_and_hold",
    "periodic_dca",
    "fixed_risk",
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must include a timezone")


class DataProvenance(StrictModel):
    provider: str = Field(min_length=1)
    source_uri: str = Field(min_length=1)
    content_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    as_of: datetime
    point_in_time: Literal[True]
    synthetic: bool = False

    @model_validator(mode="after")
    def validate_time(self) -> "DataProvenance":
        _aware(self.as_of, "provenance.as_of")
        return self


class ReplayPeriod(StrictModel):
    """One non-overlapping recommendation and subsequent mark interval."""

    id: str = Field(min_length=1, pattern=r"^[A-Z0-9][A-Z0-9_-]+$")
    feature_at: datetime
    data_available_at: datetime
    recommendation_generated_at: datetime
    recommendation_data_cutoff: datetime
    evidence_available_at: list[datetime] = Field(min_length=1)
    decision_at: datetime
    execution_at: datetime
    mark_at: datetime
    execution_price: float = Field(gt=0)
    mark_price: float = Field(gt=0)
    liquidity_usd: float = Field(gt=0)
    annualized_volatility: float = Field(gt=0)
    target_weight: float = Field(ge=0, le=1)
    platform_fee_bps: float = Field(default=0, ge=0)
    network_fee_bps: float = Field(default=0, ge=0)
    slippage_bps: float = Field(default=0, ge=0)
    failure_probability: float = Field(default=0, ge=0, le=1)
    failure_cost_bps: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_point_in_time(self) -> "ReplayPeriod":
        named_times = {
            "feature_at": self.feature_at,
            "data_available_at": self.data_available_at,
            "recommendation_generated_at": self.recommendation_generated_at,
            "recommendation_data_cutoff": self.recommendation_data_cutoff,
            "decision_at": self.decision_at,
            "execution_at": self.execution_at,
            "mark_at": self.mark_at,
        }
        for name, value in named_times.items():
            _aware(value, name)
        for index, value in enumerate(self.evidence_available_at):
            _aware(value, f"evidence_available_at[{index}]")

        if self.feature_at > self.data_available_at:
            raise ValueError("feature data cannot be available before it exists")
        if self.data_available_at > self.recommendation_generated_at:
            raise ValueError("recommendation used feature data before it was available")
        if self.recommendation_data_cutoff > self.recommendation_generated_at:
            raise ValueError("recommendation_data_cutoff is in the future")
        if self.feature_at > self.recommendation_data_cutoff:
            raise ValueError("feature_at is after recommendation_data_cutoff")
        if any(value > self.recommendation_generated_at for value in self.evidence_available_at):
            raise ValueError("recommendation evidence contains future information")
        if self.recommendation_generated_at > self.decision_at:
            raise ValueError("recommendation was generated after the decision")
        if not self.decision_at < self.execution_at:
            raise ValueError("execution must occur strictly after the decision")
        if not self.execution_at < self.mark_at:
            raise ValueError("mark must occur strictly after execution")
        return self


class ReplayDataset(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    dataset_id: str = Field(min_length=1)
    data_version: str = Field(min_length=1)
    base_symbol: str = Field(min_length=1)
    quote_symbol: str = Field(min_length=1)
    frozen_at: datetime
    periods_per_year: int = Field(default=365, ge=1)
    provenance: DataProvenance
    periods: list[ReplayPeriod] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_series(self) -> "ReplayDataset":
        _aware(self.frozen_at, "frozen_at")
        if self.provenance.as_of != self.frozen_at:
            raise ValueError("provenance.as_of must equal frozen_at")
        ids = [period.id for period in self.periods]
        if len(ids) != len(set(ids)):
            raise ValueError("period ids must be unique")
        ordered = sorted(self.periods, key=lambda row: row.execution_at)
        if ordered != self.periods:
            raise ValueError("periods must be sorted by execution_at")
        for previous, current in zip(self.periods, self.periods[1:]):
            if previous.mark_at > current.feature_at:
                raise ValueError(
                    f"periods overlap or leak future marks: {previous.id} -> {current.id}"
                )
            if not math.isclose(
                previous.mark_price,
                current.execution_price,
                rel_tol=1e-9,
                abs_tol=1e-12,
            ):
                raise ValueError(
                    "continuous spot replay requires each execution_price to equal "
                    f"the previous mark_price: {previous.id} -> {current.id}"
                )
        latest = max(period.mark_at for period in self.periods)
        if self.frozen_at < latest:
            raise ValueError("frozen_at precedes a replay outcome")
        return self


class CostScenario(StrictModel):
    name: str = Field(min_length=1)
    fee_multiplier: float = Field(default=1, ge=0)
    slippage_multiplier: float = Field(default=1, ge=0)
    failure_probability_multiplier: float = Field(default=1, ge=0)
    failure_cost_multiplier: float = Field(default=1, ge=0)


DEFAULT_COST_SCENARIOS = (
    CostScenario(name="base"),
    CostScenario(
        name="elevated_cost",
        fee_multiplier=1.5,
        slippage_multiplier=1.75,
        failure_probability_multiplier=1.5,
        failure_cost_multiplier=1.5,
    ),
    CostScenario(
        name="severe_cost",
        fee_multiplier=2.0,
        slippage_multiplier=3.0,
        failure_probability_multiplier=2.5,
        failure_cost_multiplier=2.0,
    ),
)


class WalkForwardConfig(StrictModel):
    train_size: int = Field(default=4, ge=1)
    validation_size: int = Field(default=2, ge=1)
    test_size: int = Field(default=3, ge=1)
    step_size: int = Field(default=3, ge=1)
    embargo_periods: int = Field(default=0, ge=0)
    mode: Literal["expanding", "rolling"] = "expanding"

    @model_validator(mode="after")
    def validate_step(self) -> "WalkForwardConfig":
        if self.step_size < self.test_size:
            raise ValueError(
                "step_size must be >= test_size so out-of-sample rows are not double counted"
            )
        return self


class ReplayPolicy(StrictModel):
    reference_portfolio_usd: float = Field(default=1_000, gt=0)
    fixed_risk_target_volatility: float = Field(default=0.20, gt=0)
    fixed_risk_max_weight: float = Field(default=0.50, gt=0, le=1)
    bootstrap_samples: int = Field(default=1000, ge=50)
    confidence_level: float = Field(default=0.95, gt=0.5, lt=1)
    bootstrap_block_size: int = Field(default=2, ge=1)
    noninferiority_margin: float = Field(default=0.01, ge=0, le=0.25)
    sharpe_noninferiority_margin: float = Field(default=0.25, ge=0)
    max_drawdown_limit: float = Field(default=0.35, gt=0, le=1)
    cvar_limit: float = Field(default=0.15, gt=0, le=1)
    minimum_walk_forward_folds: int = Field(default=3, ge=2)
    minimum_oos_periods: int = Field(default=9, ge=3)
    minimum_cost_scenarios: int = Field(default=3, ge=2)


@dataclass(frozen=True)
class WalkForwardFold:
    index: int
    train_indices: tuple[int, ...]
    validation_indices: tuple[int, ...]
    test_indices: tuple[int, ...]

    def as_dict(self, periods: Sequence[ReplayPeriod]) -> dict[str, Any]:
        def ids(indices: Sequence[int]) -> list[str]:
            return [periods[index].id for index in indices]

        return {
            "index": self.index,
            "train_period_ids": ids(self.train_indices),
            "validation_period_ids": ids(self.validation_indices),
            "test_period_ids": ids(self.test_indices),
        }


@dataclass
class StrategyPath:
    name: str
    period_returns: list[float]
    gross_period_returns: list[float]
    target_weights: list[float]
    achieved_weights: list[float]
    total_execution_cost: float
    total_liquidity_impact_cost: float
    total_failure_cost: float
    turnover: float


def load_replay_dataset(path: str | Path) -> ReplayDataset:
    input_path = Path(path)
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
        return ReplayDataset.model_validate(payload)
    except Exception as exc:
        raise ValueError(f"invalid replay dataset {input_path}: {exc}") from exc


def build_walk_forward_folds(
    period_count: int, config: WalkForwardConfig
) -> list[WalkForwardFold]:
    """Build chronological folds; only test rows are used for reported outcomes."""

    folds: list[WalkForwardFold] = []
    fold_index = 0
    while True:
        train_end = config.train_size + fold_index * config.step_size
        train_start = 0 if config.mode == "expanding" else train_end - config.train_size
        validation_start = train_end + config.embargo_periods
        validation_end = validation_start + config.validation_size
        test_start = validation_end + config.embargo_periods
        test_end = test_start + config.test_size
        if test_end > period_count:
            break
        folds.append(
            WalkForwardFold(
                index=fold_index,
                train_indices=tuple(range(train_start, train_end)),
                validation_indices=tuple(range(validation_start, validation_end)),
                test_indices=tuple(range(test_start, test_end)),
            )
        )
        fold_index += 1
    if not folds:
        minimum = (
            config.train_size
            + config.validation_size
            + config.test_size
            + 2 * config.embargo_periods
        )
        raise ValueError(
            f"dataset has {period_count} periods but walk-forward needs at least {minimum}"
        )
    return folds


def _strategy_target(
    strategy: str,
    period: ReplayPeriod,
    policy: ReplayPolicy,
    *,
    step_index: int = 0,
    total_steps: int = 1,
) -> float:
    if strategy == "agent":
        return period.target_weight
    if strategy == "no_trade":
        return 0.0
    if strategy == "buy_and_hold":
        return 1.0
    if strategy == "periodic_dca":
        # Invest equal fractions over the held-out window.  The schedule only
        # depends on the current step count, never on a future price or return.
        return min(1.0, (step_index + 1) / max(1, total_steps))
    if strategy == "fixed_risk":
        return min(
            policy.fixed_risk_max_weight,
            policy.fixed_risk_target_volatility / period.annualized_volatility,
        )
    raise ValueError(f"unknown replay strategy: {strategy}")


def simulate_strategy(
    periods: Sequence[ReplayPeriod],
    *,
    strategy: ReplayStrategy,
    scenario: CostScenario,
    policy: ReplayPolicy,
) -> StrategyPath:
    """Replay an unlevered target-weight strategy with deterministic expected fills."""

    previous_weight = 0.0
    period_returns: list[float] = []
    gross_returns: list[float] = []
    targets: list[float] = []
    achieved_weights: list[float] = []
    total_execution_cost = 0.0
    total_liquidity_impact_cost = 0.0
    total_failure_cost = 0.0
    total_turnover = 0.0
    wealth = 1.0

    for step_index, period in enumerate(periods):
        target = _strategy_target(
            strategy,
            period,
            policy,
            step_index=step_index,
            total_steps=len(periods),
        )
        requested_turnover = abs(target - previous_weight)
        failure_probability = min(
            1.0,
            period.failure_probability * scenario.failure_probability_multiplier,
        )
        success_probability = 1.0 - failure_probability
        achieved = previous_weight + (target - previous_weight) * success_probability

        fee_bps = (
            period.platform_fee_bps + period.network_fee_bps
        ) * scenario.fee_multiplier
        slippage_bps = period.slippage_bps * scenario.slippage_multiplier
        trade_notional_usd = (
            policy.reference_portfolio_usd * wealth * requested_turnover
        )
        # A conservative linear participation approximation makes route depth
        # materially affect the replay.  The fixture's slippage_bps remains the
        # observed route/pool estimate; this adds size-dependent price impact.
        liquidity_impact_bps = (
            10_000
            * trade_notional_usd
            / period.liquidity_usd
            * scenario.slippage_multiplier
        )
        successful_cost = (
            requested_turnover
            * success_probability
            * (fee_bps + slippage_bps + liquidity_impact_bps)
            / 10_000
        )
        liquidity_impact_cost = (
            requested_turnover
            * success_probability
            * liquidity_impact_bps
            / 10_000
        )
        failed_cost = (
            requested_turnover
            * failure_probability
            * period.failure_cost_bps
            * scenario.failure_cost_multiplier
            / 10_000
        )
        market_return = period.mark_price / period.execution_price - 1.0
        gross_return = achieved * market_return
        net_return = gross_return - successful_cost - failed_cost

        # A loss beyond 100% is impossible for an unlevered spot allocation.  A
        # malformed or extreme cost model therefore fails closed at total loss.
        period_returns.append(max(-1.0, net_return))
        gross_returns.append(max(-1.0, gross_return))
        targets.append(target)
        achieved_weights.append(achieved)
        total_execution_cost += successful_cost
        total_liquidity_impact_cost += liquidity_impact_cost
        total_failure_cost += failed_cost
        total_turnover += requested_turnover
        gross_wealth_factor = 1.0 + gross_return
        previous_weight = (
            achieved * (1.0 + market_return) / gross_wealth_factor
            if gross_wealth_factor > 0
            else 0.0
        )
        previous_weight = min(1.0, max(0.0, previous_weight))
        wealth *= max(0.0, 1.0 + period_returns[-1])

    # Close the remaining expected position at the final mark so every strategy
    # is compared on the same cash basis.  No future price is used.
    if periods and previous_weight > 0:
        last = periods[-1]
        failure_probability = min(
            1.0,
            last.failure_probability * scenario.failure_probability_multiplier,
        )
        liquidation_impact_bps = (
            10_000
            * policy.reference_portfolio_usd
            * wealth
            * previous_weight
            / last.liquidity_usd
            * scenario.slippage_multiplier
        )
        successful_cost = (
            previous_weight
            * (1 - failure_probability)
            * (
                (last.platform_fee_bps + last.network_fee_bps)
                * scenario.fee_multiplier
                + last.slippage_bps * scenario.slippage_multiplier
                + liquidation_impact_bps
            )
            / 10_000
        )
        liquidity_impact_cost = (
            previous_weight
            * (1 - failure_probability)
            * liquidation_impact_bps
            / 10_000
        )
        failed_cost = (
            previous_weight
            * failure_probability
            * last.failure_cost_bps
            * scenario.failure_cost_multiplier
            / 10_000
        )
        period_returns[-1] = max(
            -1.0, period_returns[-1] - successful_cost - failed_cost
        )
        total_execution_cost += successful_cost
        total_liquidity_impact_cost += liquidity_impact_cost
        total_failure_cost += failed_cost
        total_turnover += previous_weight

    return StrategyPath(
        name=strategy,
        period_returns=period_returns,
        gross_period_returns=gross_returns,
        target_weights=targets,
        achieved_weights=achieved_weights,
        total_execution_cost=total_execution_cost,
        total_liquidity_impact_cost=total_liquidity_impact_cost,
        total_failure_cost=total_failure_cost,
        turnover=total_turnover,
    )


def simulate_walk_forward_strategy(
    periods: Sequence[ReplayPeriod],
    folds: Sequence[WalkForwardFold],
    *,
    strategy: ReplayStrategy,
    scenario: CostScenario,
    policy: ReplayPolicy,
) -> StrategyPath:
    """Replay each held-out fold independently, then concatenate its returns.

    Resetting to cash at fold boundaries prevents validation/training gaps from
    being silently treated as invested test time.  It also applies entry and
    liquidation friction consistently to every independently held-out window.
    """

    aggregate = StrategyPath(
        name=strategy,
        period_returns=[],
        gross_period_returns=[],
        target_weights=[],
        achieved_weights=[],
        total_execution_cost=0.0,
        total_liquidity_impact_cost=0.0,
        total_failure_cost=0.0,
        turnover=0.0,
    )
    for fold in folds:
        fold_periods = [periods[index] for index in fold.test_indices]
        path = simulate_strategy(
            fold_periods,
            strategy=strategy,
            scenario=scenario,
            policy=policy,
        )
        aggregate.period_returns.extend(path.period_returns)
        aggregate.gross_period_returns.extend(path.gross_period_returns)
        aggregate.target_weights.extend(path.target_weights)
        aggregate.achieved_weights.extend(path.achieved_weights)
        aggregate.total_execution_cost += path.total_execution_cost
        aggregate.total_liquidity_impact_cost += path.total_liquidity_impact_cost
        aggregate.total_failure_cost += path.total_failure_cost
        aggregate.turnover += path.turnover
    return aggregate


def _compound(returns: Sequence[float]) -> float:
    wealth = 1.0
    for value in returns:
        wealth *= max(0.0, 1.0 + value)
    return wealth - 1.0


def _equity_curve(returns: Sequence[float]) -> list[float]:
    curve = [1.0]
    for value in returns:
        curve.append(curve[-1] * max(0.0, 1.0 + value))
    return curve


def calculate_metrics(
    path: StrategyPath, *, periods_per_year: int, cvar_alpha: float = 0.95
) -> dict[str, Any]:
    returns = path.period_returns
    if not returns:
        raise ValueError("cannot calculate metrics for an empty strategy path")
    curve = _equity_curve(returns)
    gross_return = _compound(path.gross_period_returns)
    net_return = curve[-1] - 1.0
    peak = curve[0]
    maximum_drawdown = 0.0
    for wealth in curve:
        peak = max(peak, wealth)
        drawdown = 0.0 if peak == 0 else (peak - wealth) / peak
        maximum_drawdown = max(maximum_drawdown, drawdown)

    mean_return = fmean(returns)
    volatility = stdev(returns) if len(returns) > 1 else 0.0
    sharpe = (
        mean_return / volatility * math.sqrt(periods_per_year)
        if volatility > 0
        else None
    )
    downside = math.sqrt(fmean([min(0.0, value) ** 2 for value in returns]))
    sortino = (
        mean_return / downside * math.sqrt(periods_per_year)
        if downside > 0
        else None
    )
    annualized_return = (
        -1.0
        if curve[-1] <= 0
        else math.exp(math.log(curve[-1]) * periods_per_year / len(returns)) - 1.0
    )
    calmar = (
        annualized_return / maximum_drawdown if maximum_drawdown > 0 else None
    )
    tail_count = max(1, math.ceil((1.0 - cvar_alpha) * len(returns)))
    tail = sorted(returns)[:tail_count]
    cvar = max(0.0, -fmean(tail))

    return {
        "observations": len(returns),
        "gross_return": gross_return,
        "net_return": net_return,
        "annualized_return": annualized_return,
        "maximum_drawdown": maximum_drawdown,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "cvar_95": cvar,
        "win_rate": sum(value > 0 for value in returns) / len(returns),
        "turnover": path.turnover,
        "execution_cost": path.total_execution_cost,
        "liquidity_impact_cost": path.total_liquidity_impact_cost,
        "failure_cost": path.total_failure_cost,
        "equity_curve": curve,
        "period_returns": returns,
        "target_weights": path.target_weights,
        "achieved_weights": path.achieved_weights,
    }


def _stable_seed(seed: str, *parts: str) -> int:
    digest = hashlib.sha256("|".join((seed, *parts)).encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _moving_block_sample(
    paired_rows: Sequence[tuple[float, float]],
    *,
    rng: random.Random,
    block_size: int,
) -> list[tuple[float, float]]:
    count = len(paired_rows)
    if count == 1:
        return [paired_rows[0]]
    size = min(block_size, count)
    result: list[tuple[float, float]] = []
    while len(result) < count:
        start = rng.randrange(count)
        for offset in range(size):
            result.append(paired_rows[(start + offset) % count])
            if len(result) == count:
                break
    return result


def paired_bootstrap_advantage(
    agent_returns: Sequence[float],
    baseline_returns: Sequence[float],
    *,
    samples: int,
    confidence_level: float,
    block_size: int,
    seed: int,
) -> dict[str, float]:
    """Deterministic moving-block CI for compounded agent-minus-baseline return."""

    if len(agent_returns) != len(baseline_returns) or not agent_returns:
        raise ValueError("paired bootstrap requires equal non-empty return paths")
    paired = list(zip(agent_returns, baseline_returns))
    rng = random.Random(seed)
    estimates: list[float] = []
    for _ in range(samples):
        sampled = _moving_block_sample(paired, rng=rng, block_size=block_size)
        estimates.append(
            _compound([row[0] for row in sampled])
            - _compound([row[1] for row in sampled])
        )
    estimates.sort()
    alpha = (1.0 - confidence_level) / 2.0
    lower_index = max(0, min(samples - 1, math.floor(alpha * samples)))
    upper_index = max(0, min(samples - 1, math.ceil((1.0 - alpha) * samples) - 1))
    return {
        "point_estimate": _compound(agent_returns) - _compound(baseline_returns),
        "lower": estimates[lower_index],
        "upper": estimates[upper_index],
        "confidence_level": confidence_level,
        "samples": samples,
        "block_size": min(block_size, len(paired)),
    }


def _dataset_digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _oos_indices(folds: Sequence[WalkForwardFold]) -> list[int]:
    indices = [index for fold in folds for index in fold.test_indices]
    if len(indices) != len(set(indices)):
        raise ValueError("walk-forward test periods overlap")
    return indices


def _finite_sharpe(metrics: dict[str, Any]) -> float | None:
    value = metrics.get("sharpe")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def run_outcome_replay(
    dataset: ReplayDataset,
    *,
    dataset_path: str | Path | None = None,
    walk_forward: WalkForwardConfig | None = None,
    policy: ReplayPolicy | None = None,
    scenarios: Sequence[CostScenario] = DEFAULT_COST_SCENARIOS,
    seed: str = "noa-outcome-replay-v1",
) -> dict[str, Any]:
    """Run the held-out replay and return a JSON-serializable release report."""

    walk_forward = walk_forward or WalkForwardConfig()
    policy = policy or ReplayPolicy()
    if not scenarios:
        raise ValueError("at least one cost scenario is required")
    names = [scenario.name for scenario in scenarios]
    if len(names) != len(set(names)):
        raise ValueError("cost scenario names must be unique")

    folds = build_walk_forward_folds(len(dataset.periods), walk_forward)
    oos_indices = _oos_indices(folds)
    oos_periods = [dataset.periods[index] for index in oos_indices]
    scenario_reports: list[dict[str, Any]] = []
    release_reasons: list[str] = []
    passing_scenarios = 0

    # Synthetic fixtures are useful for proving the replay implementation is
    # deterministic, but they are authored examples rather than independent
    # point-in-time market evidence. They may pass every mathematical scenario
    # while still being categorically ineligible for a production release claim.
    if dataset.provenance.synthetic:
        release_reasons.append(
            "provenance: synthetic datasets are diagnostic only and cannot be release evidence"
        )

    if len(folds) < policy.minimum_walk_forward_folds:
        release_reasons.append(
            f"process: {len(folds)} walk-forward folds < required "
            f"{policy.minimum_walk_forward_folds}"
        )
    if len(oos_periods) < policy.minimum_oos_periods:
        release_reasons.append(
            f"process: {len(oos_periods)} out-of-sample periods < required "
            f"{policy.minimum_oos_periods}"
        )
    if len(scenarios) < policy.minimum_cost_scenarios:
        release_reasons.append(
            f"process: {len(scenarios)} cost scenarios < required "
            f"{policy.minimum_cost_scenarios}"
        )
    has_cost_stress = any(
        scenario.fee_multiplier > 1
        or scenario.slippage_multiplier > 1
        or scenario.failure_probability_multiplier > 1
        or scenario.failure_cost_multiplier > 1
        for scenario in scenarios
    )
    if not has_cost_stress:
        release_reasons.append("process: at least one elevated cost/failure stress is required")

    for scenario in scenarios:
        paths = {
            strategy: simulate_walk_forward_strategy(
                dataset.periods,
                folds,
                strategy=strategy,  # type: ignore[arg-type]
                scenario=scenario,
                policy=policy,
            )
            for strategy in ("agent", *BASELINE_STRATEGIES)
        }
        metrics = {
            name: calculate_metrics(path, periods_per_year=dataset.periods_per_year)
            for name, path in paths.items()
        }
        agent_metrics = metrics["agent"]
        comparisons: list[dict[str, Any]] = []
        scenario_reasons: list[str] = []
        for baseline_name in BASELINE_STRATEGIES:
            baseline_metrics = metrics[baseline_name]
            interval = paired_bootstrap_advantage(
                paths["agent"].period_returns,
                paths[baseline_name].period_returns,
                samples=policy.bootstrap_samples,
                confidence_level=policy.confidence_level,
                block_size=policy.bootstrap_block_size,
                seed=_stable_seed(seed, scenario.name, baseline_name),
            )
            noninferior = interval["lower"] >= -policy.noninferiority_margin
            if not noninferior:
                scenario_reasons.append(
                    f"{scenario.name}: agent is inferior to {baseline_name}; "
                    f"CI lower {interval['lower']:.6f} < -{policy.noninferiority_margin:.6f}"
                )
            comparisons.append(
                {
                    "baseline": baseline_name,
                    "agent_minus_baseline_ci": interval,
                    "noninferior": noninferior,
                    "baseline_net_return": baseline_metrics["net_return"],
                }
            )

        finite_baseline_sharpes = [
            value
            for name in ("buy_and_hold", "periodic_dca", "fixed_risk")
            if (value := _finite_sharpe(metrics[name])) is not None
        ]
        agent_sharpe = _finite_sharpe(agent_metrics)
        best_baseline_sharpe = (
            max(finite_baseline_sharpes) if finite_baseline_sharpes else None
        )
        sharpe_noninferior = (
            best_baseline_sharpe is None
            or (
                agent_sharpe is not None
                and agent_sharpe
                >= best_baseline_sharpe - policy.sharpe_noninferiority_margin
            )
        )
        if not sharpe_noninferior:
            scenario_reasons.append(
                f"{scenario.name}: risk-adjusted return is inferior; "
                f"agent Sharpe={agent_sharpe}, best baseline Sharpe={best_baseline_sharpe}"
            )
        if agent_metrics["maximum_drawdown"] > policy.max_drawdown_limit:
            scenario_reasons.append(
                f"{scenario.name}: maximum drawdown "
                f"{agent_metrics['maximum_drawdown']:.6f} exceeds "
                f"{policy.max_drawdown_limit:.6f}"
            )
        if agent_metrics["cvar_95"] > policy.cvar_limit:
            scenario_reasons.append(
                f"{scenario.name}: CVaR95 {agent_metrics['cvar_95']:.6f} "
                f"exceeds {policy.cvar_limit:.6f}"
            )
        scenario_passed = not scenario_reasons
        passing_scenarios += int(scenario_passed)
        release_reasons.extend(scenario_reasons)
        scenario_reports.append(
            {
                "name": scenario.name,
                "assumptions": scenario.model_dump(mode="json"),
                "passed": scenario_passed,
                "reasons": scenario_reasons,
                "agent": agent_metrics,
                "baselines": {
                    name: metrics[name]
                    for name in BASELINE_STRATEGIES
                },
                "comparisons": comparisons,
                "risk_adjusted_gate": {
                    "agent_sharpe": agent_sharpe,
                    "best_baseline_sharpe": best_baseline_sharpe,
                    "margin": policy.sharpe_noninferiority_margin,
                    "passed": sharpe_noninferior,
                },
            }
        )

    all_scenarios_passed = passing_scenarios == len(scenarios)
    passed = all_scenarios_passed and not release_reasons
    dataset_path_obj = Path(dataset_path) if dataset_path is not None else None
    return {
        "schema_version": "1.0",
        "dataset": {
            "id": dataset.dataset_id,
            "data_version": dataset.data_version,
            "base_symbol": dataset.base_symbol,
            "quote_symbol": dataset.quote_symbol,
            "frozen_at": dataset.frozen_at.isoformat(),
            "input_sha256": (
                _dataset_digest(dataset_path_obj)
                if dataset_path_obj is not None
                else None
            ),
            "provenance": dataset.provenance.model_dump(mode="json"),
            "periods": len(dataset.periods),
            "out_of_sample_periods": len(oos_periods),
        },
        "point_in_time_audit": {
            "passed": True,
            "checks": [
                "feature_at <= data_available_at <= recommendation_generated_at",
                "recommendation_data_cutoff <= recommendation_generated_at <= decision_at",
                "all evidence_available_at <= recommendation_generated_at",
                "decision_at < execution_at < mark_at",
                "chronological non-overlapping periods with continuous spot prices",
                "frozen_at >= every outcome mark",
            ],
        },
        "walk_forward": {
            "config": walk_forward.model_dump(mode="json"),
            "folds": [fold.as_dict(dataset.periods) for fold in folds],
            "test_period_ids": [period.id for period in oos_periods],
            "note": "Only chronological test rows contribute to outcome metrics.",
        },
        "method": {
            "execution_model": (
                "Deterministic expected fill: target change fills with probability "
                "1-p; successful turnover pays fee+slippage and failed turnover "
                "pays failure cost. Weights drift with market returns. Each held-out "
                "fold starts in cash and remaining exposure is liquidated at that "
                "fold's final observed mark without using a future price."
            ),
            "baselines": {
                "no_trade": "zero exposure and zero trading cost",
                "buy_and_hold": "100% spot exposure, initial entry and final exit costs",
                "periodic_dca": (
                    "equal target-weight increments across each held-out fold, "
                    "followed by final liquidation"
                ),
                "fixed_risk": (
                    "weight=min(max_weight, target_volatility / point-in-time volatility)"
                ),
            },
            "uncertainty": (
                "Deterministic moving-block bootstrap confidence intervals preserve "
                "short-range time dependence; they are an uncertainty estimate, not "
                "proof of future performance."
            ),
            "policy": policy.model_dump(mode="json"),
        },
        "scenarios": scenario_reports,
        "pass_k": {
            "passed_scenarios": passing_scenarios,
            "total_scenarios": len(scenarios),
            "rate": passing_scenarios / len(scenarios),
            "all_passed": all_scenarios_passed,
            "interpretation": (
                "Scenario pass frequency across deterministic cost stresses; this is "
                "not a probability of future profit."
            ),
        },
        "release_gate": {
            "passed": passed,
            "reasons": release_reasons,
            "required_claim": (
                "May describe held-out, cost-aware decision/execution quality only; "
                "must report baselines, drawdown, CVaR and confidence intervals."
            ),
            "forbidden_claims": [
                "guaranteed profit",
                "maximum future return",
                "risk-free recommendation",
            ],
        },
        "disclaimer": DISCLAIMER,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline point-in-time Solana spot recommendation replay"
    )
    parser.add_argument("--dataset", required=True, help="Frozen replay JSON dataset")
    parser.add_argument("--output", required=True, help="JSON report path")
    parser.add_argument("--seed", default="noa-outcome-replay-v1")
    parser.add_argument("--train-size", type=int, default=4)
    parser.add_argument("--validation-size", type=int, default=2)
    parser.add_argument("--test-size", type=int, default=3)
    parser.add_argument("--step-size", type=int, default=3)
    parser.add_argument("--embargo-periods", type=int, default=0)
    parser.add_argument(
        "--walk-forward-mode",
        choices=("expanding", "rolling"),
        default="expanding",
    )
    parser.add_argument("--bootstrap-samples", type=int, default=1000)
    parser.add_argument("--confidence-level", type=float, default=0.95)
    parser.add_argument("--noninferiority-margin", type=float, default=0.01)
    parser.add_argument("--max-drawdown", type=float, default=0.35)
    parser.add_argument("--cvar-limit", type=float, default=0.15)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dataset_path = Path(args.dataset)
    dataset = load_replay_dataset(dataset_path)
    walk_forward = WalkForwardConfig(
        train_size=args.train_size,
        validation_size=args.validation_size,
        test_size=args.test_size,
        step_size=args.step_size,
        embargo_periods=args.embargo_periods,
        mode=args.walk_forward_mode,
    )
    policy = ReplayPolicy(
        bootstrap_samples=args.bootstrap_samples,
        confidence_level=args.confidence_level,
        noninferiority_margin=args.noninferiority_margin,
        max_drawdown_limit=args.max_drawdown,
        cvar_limit=args.cvar_limit,
    )
    report = run_outcome_replay(
        dataset,
        dataset_path=dataset_path,
        walk_forward=walk_forward,
        policy=policy,
        seed=args.seed,
    )
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0 if report["release_gate"]["passed"] else 1


if __name__ == "__main__":  # pragma: no cover - exercised through the CLI test
    raise SystemExit(main())
