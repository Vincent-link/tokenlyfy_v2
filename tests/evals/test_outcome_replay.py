from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.noa.outcome_replay import (
    DISCLAIMER,
    CostScenario,
    ReplayDataset,
    ReplayPolicy,
    StrategyPath,
    WalkForwardConfig,
    build_walk_forward_folds,
    calculate_metrics,
    load_replay_dataset,
    main,
    paired_bootstrap_advantage,
    run_outcome_replay,
    simulate_strategy,
    simulate_walk_forward_strategy,
)


FIXTURE = Path("evals/noa/datasets/outcome_replay_synthetic_v1.json")


@pytest.fixture(scope="module")
def dataset():
    return load_replay_dataset(FIXTURE)


def _payload() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_synthetic_dataset_is_strictly_valid_and_frozen(dataset):
    assert dataset.schema_version == "1.0"
    assert len(dataset.periods) == 18
    assert dataset.provenance.point_in_time is True
    assert dataset.provenance.synthetic is True
    assert max(row.mark_at for row in dataset.periods) <= dataset.frozen_at


@pytest.mark.parametrize(
    "field,value,error",
    [
        (
            "evidence_available_at",
            ["2026-01-02T00:00:00Z"],
            "future information",
        ),
        (
            "recommendation_data_cutoff",
            "2026-01-02T00:00:00Z",
            "data_cutoff is in the future",
        ),
        (
            "recommendation_generated_at",
            "2026-01-01T23:02:00Z",
            "generated after the decision",
        ),
        (
            "execution_at",
            "2026-01-01T22:00:00Z",
            "execution must occur strictly after",
        ),
    ],
)
def test_point_in_time_contract_rejects_future_leakage(field, value, error):
    payload = _payload()
    payload["periods"][0][field] = value
    with pytest.raises(ValidationError, match=error):
        ReplayDataset.model_validate(payload)


def test_point_in_time_contract_requires_timezone():
    payload = _payload()
    payload["periods"][0]["decision_at"] = "2026-01-01T23:01:00"
    with pytest.raises(ValidationError, match="timezone"):
        ReplayDataset.model_validate(payload)


def test_series_rejects_unsorted_and_discontinuous_periods():
    unsorted_payload = _payload()
    unsorted_payload["periods"][0], unsorted_payload["periods"][1] = (
        unsorted_payload["periods"][1],
        unsorted_payload["periods"][0],
    )
    with pytest.raises(ValidationError, match="sorted"):
        ReplayDataset.model_validate(unsorted_payload)

    discontinuous_payload = _payload()
    discontinuous_payload["periods"][1]["execution_price"] = 999
    with pytest.raises(ValidationError, match="continuous spot replay"):
        ReplayDataset.model_validate(discontinuous_payload)


def test_walk_forward_is_chronological_disjoint_and_deterministic(dataset):
    config = WalkForwardConfig(
        train_size=4, validation_size=2, test_size=3, step_size=3
    )
    folds = build_walk_forward_folds(len(dataset.periods), config)
    assert len(folds) == 4
    assert folds[0].train_indices == (0, 1, 2, 3)
    assert folds[0].validation_indices == (4, 5)
    assert folds[0].test_indices == (6, 7, 8)
    assert folds[-1].test_indices == (15, 16, 17)
    all_tests = [index for fold in folds for index in fold.test_indices]
    assert all_tests == list(range(6, 18))
    assert len(all_tests) == len(set(all_tests))


def test_walk_forward_supports_rolling_and_embargo():
    config = WalkForwardConfig(
        train_size=3,
        validation_size=1,
        test_size=2,
        step_size=2,
        embargo_periods=1,
        mode="rolling",
    )
    folds = build_walk_forward_folds(12, config)
    assert folds[0].train_indices == (0, 1, 2)
    assert folds[0].validation_indices == (4,)
    assert folds[0].test_indices == (6, 7)
    assert folds[1].train_indices == (2, 3, 4)
    assert folds[1].test_indices == (8, 9)


def test_walk_forward_refuses_overlapping_oos_and_insufficient_data():
    with pytest.raises(ValidationError, match="step_size"):
        WalkForwardConfig(test_size=3, step_size=2)
    with pytest.raises(ValueError, match="needs at least"):
        build_walk_forward_folds(
            4, WalkForwardConfig(train_size=2, validation_size=1, test_size=2)
        )


def test_walk_forward_replay_resets_exposure_at_each_test_fold(dataset):
    folds = build_walk_forward_folds(
        len(dataset.periods),
        WalkForwardConfig(train_size=4, validation_size=2, test_size=3, step_size=3),
    )
    path = simulate_walk_forward_strategy(
        dataset.periods,
        folds[:2],
        strategy="buy_and_hold",
        scenario=CostScenario(name="base"),
        policy=ReplayPolicy(bootstrap_samples=50),
    )
    assert len(path.period_returns) == 6
    # Each independent fold enters and liquidates instead of carrying hidden
    # exposure through the periods that are outside its test window.
    assert path.turnover > 3.5


def test_all_required_baselines_are_executable(dataset):
    periods = dataset.periods[6:9]
    policy = ReplayPolicy(bootstrap_samples=50)
    scenario = CostScenario(name="base")
    no_trade = simulate_strategy(
        periods, strategy="no_trade", scenario=scenario, policy=policy
    )
    hold = simulate_strategy(
        periods, strategy="buy_and_hold", scenario=scenario, policy=policy
    )
    dca = simulate_strategy(
        periods, strategy="periodic_dca", scenario=scenario, policy=policy
    )
    fixed = simulate_strategy(
        periods, strategy="fixed_risk", scenario=scenario, policy=policy
    )

    assert no_trade.period_returns == [0.0, 0.0, 0.0]
    assert hold.target_weights == [1.0, 1.0, 1.0]
    assert dca.target_weights == pytest.approx([1 / 3, 2 / 3, 1.0])
    assert all(0 < weight <= policy.fixed_risk_max_weight for weight in fixed.target_weights)


def test_fees_slippage_pool_impact_and_failure_cost_reduce_returns(dataset):
    period = dataset.periods[0]
    policy = ReplayPolicy(bootstrap_samples=50, reference_portfolio_usd=50_000)
    zero_cost = period.model_copy(
        update={
            "platform_fee_bps": 0,
            "network_fee_bps": 0,
            "slippage_bps": 0,
            "failure_probability": 0,
            "failure_cost_bps": 0,
        }
    )
    costly = simulate_strategy(
        [period], strategy="agent", scenario=CostScenario(name="base"), policy=policy
    )
    free = simulate_strategy(
        [zero_cost], strategy="agent", scenario=CostScenario(name="base"), policy=policy
    )

    assert costly.period_returns[0] < free.period_returns[0]
    assert costly.total_execution_cost > 0
    assert costly.total_liquidity_impact_cost > 0
    assert costly.total_failure_cost > 0


def test_cost_stress_is_harsher_for_same_positive_period(dataset):
    period = dataset.periods[0]
    policy = ReplayPolicy(bootstrap_samples=50)
    base = simulate_strategy(
        [period], strategy="agent", scenario=CostScenario(name="base"), policy=policy
    )
    severe = simulate_strategy(
        [period],
        strategy="agent",
        scenario=CostScenario(
            name="severe",
            fee_multiplier=3,
            slippage_multiplier=4,
            failure_probability_multiplier=3,
            failure_cost_multiplier=2,
        ),
        policy=policy,
    )
    assert severe.period_returns[0] < base.period_returns[0]
    assert severe.total_execution_cost > base.total_execution_cost
    assert severe.total_failure_cost > base.total_failure_cost


def test_metrics_cover_return_drawdown_ratios_and_tail_risk():
    path = StrategyPath(
        name="known",
        period_returns=[0.10, -0.10],
        gross_period_returns=[0.10, -0.10],
        target_weights=[1, 1],
        achieved_weights=[1, 1],
        total_execution_cost=0,
        total_liquidity_impact_cost=0,
        total_failure_cost=0,
        turnover=1,
    )
    metrics = calculate_metrics(path, periods_per_year=2)
    assert metrics["net_return"] == pytest.approx(-0.01)
    assert metrics["maximum_drawdown"] == pytest.approx(0.10)
    assert metrics["cvar_95"] == pytest.approx(0.10)
    assert metrics["sharpe"] == pytest.approx(0.0)
    assert metrics["sortino"] == pytest.approx(0.0)
    assert metrics["calmar"] < 0


def test_paired_block_bootstrap_is_reproducible():
    kwargs = {
        "agent_returns": [0.03, -0.01, 0.04, -0.01],
        "baseline_returns": [0.01, -0.02, 0.01, -0.02],
        "samples": 200,
        "confidence_level": 0.95,
        "block_size": 2,
        "seed": 42,
    }
    first = paired_bootstrap_advantage(**kwargs)
    second = paired_bootstrap_advantage(**kwargs)
    assert first == second
    assert first["lower"] <= first["point_estimate"] <= first["upper"]
    assert first["lower"] > 0


def test_full_replay_passes_scenarios_but_blocks_synthetic_release_claim(dataset):
    policy = ReplayPolicy(bootstrap_samples=200)
    report = run_outcome_replay(
        dataset, dataset_path=FIXTURE, policy=policy, seed="stable"
    )

    assert report["point_in_time_audit"]["passed"]
    assert not report["release_gate"]["passed"]
    assert any(
        "synthetic datasets are diagnostic only" in reason
        for reason in report["release_gate"]["reasons"]
    )
    assert report["pass_k"] == {
        "passed_scenarios": 3,
        "total_scenarios": 3,
        "rate": 1.0,
        "all_passed": True,
        "interpretation": (
            "Scenario pass frequency across deterministic cost stresses; this is "
            "not a probability of future profit."
        ),
    }
    assert report["dataset"]["input_sha256"].startswith("sha256:")
    assert report["disclaimer"] == DISCLAIMER
    assert "不代表或保证未来收益" in report["disclaimer"]
    for scenario in report["scenarios"]:
        assert set(scenario["baselines"]) == {
            "no_trade",
            "buy_and_hold",
            "periodic_dca",
            "fixed_risk",
        }
        assert len(scenario["comparisons"]) == 4
        assert "maximum_drawdown" in scenario["agent"]
        assert "cvar_95" in scenario["agent"]
        assert "sharpe" in scenario["agent"]
        assert "sortino" in scenario["agent"]
        assert "calmar" in scenario["agent"]


def test_release_fails_when_agent_is_worse_than_no_trade(dataset):
    bad_periods = []
    for period in dataset.periods:
        losing = period.mark_price < period.execution_price
        bad_periods.append(period.model_copy(update={"target_weight": 1.0 if losing else 0.0}))
    bad_dataset = dataset.model_copy(update={"periods": bad_periods})
    report = run_outcome_replay(
        bad_dataset,
        policy=ReplayPolicy(bootstrap_samples=100, noninferiority_margin=0),
        scenarios=[CostScenario(name="base")],
        seed="bad-policy",
    )
    assert not report["release_gate"]["passed"]
    assert any("inferior to no_trade" in reason for reason in report["release_gate"]["reasons"])


def test_risk_limits_block_release_even_when_return_is_positive(dataset):
    report = run_outcome_replay(
        dataset,
        policy=ReplayPolicy(
            bootstrap_samples=100,
            max_drawdown_limit=0.001,
            cvar_limit=0.001,
        ),
        scenarios=[CostScenario(name="base")],
    )
    assert not report["release_gate"]["passed"]
    reasons = " ".join(report["release_gate"]["reasons"])
    assert "maximum drawdown" in reasons
    assert "CVaR95" in reasons


def test_small_or_unstressed_runs_are_diagnostic_not_release_evidence(dataset):
    report = run_outcome_replay(
        dataset,
        walk_forward=WalkForwardConfig(
            train_size=12, validation_size=2, test_size=2, step_size=2
        ),
        policy=ReplayPolicy(bootstrap_samples=50),
        scenarios=[CostScenario(name="base")],
    )
    assert not report["release_gate"]["passed"]
    reasons = " ".join(report["release_gate"]["reasons"])
    assert "walk-forward folds" in reasons
    assert "out-of-sample periods" in reasons
    assert "cost scenarios" in reasons
    assert "cost/failure stress" in reasons


def test_cli_writes_deterministic_json_report(tmp_path):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    args = [
        "--dataset",
        str(FIXTURE),
        "--output",
        str(first),
        "--seed",
        "cli-stable",
        "--bootstrap-samples",
        "100",
    ]
    assert main(args) == 1
    args[3] = str(second)
    assert main(args) == 1
    first_payload = json.loads(first.read_text(encoding="utf-8"))
    second_payload = json.loads(second.read_text(encoding="utf-8"))
    assert first_payload == second_payload
    assert not first_payload["release_gate"]["passed"]
    assert first_payload["pass_k"]["all_passed"]
