from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from hello_agents.api.trading_chat_ui import (
    build_safe_follow_up_actions,
    trusted_asset_refs_from_tool_result,
)
from hello_agents.trading.recommendation import (
    CandidateDecision,
    CandidateEvidence,
    DecisionConstraints,
    RecommendationDecision,
    build_recommendation_actions,
    enforce_recommendation_reply,
    evaluate_candidate,
    evaluate_recommendations,
    recommendation_from_decisions,
)
from hello_agents.trading.prompts import (
    TRADING_REASONING_PROMPT_EXTRA,
    TRADING_SYSTEM_PROMPT,
)
from hello_agents.trading.tools.solana_assets import (
    CompareSolanaTokensTool,
    DiscoverSolanaAssetsTool,
)


NOW = datetime(2026, 9, 7, 8, 0, tzinfo=timezone.utc)


def _complete_candidate(
    symbol: str = "GOOD",
    mint: str = "A" * 32,
    **overrides,
) -> CandidateEvidence:
    values = {
        "mint": mint,
        "symbol": symbol,
        "name": symbol.title(),
        "verified": True,
        "tradable": True,
        "mint_authority_disabled": True,
        "freeze_authority_disabled": True,
        "liquidity_usd": 2_000_000,
        "entry_price_impact_bps": 20,
        "exit_price_impact_bps": 25,
        "total_fee_bps": 20,
        "top_holders_percentage": 10,
        "data_observed_at": NOW - timedelta(seconds=5),
        "technical_check_score": 90,
        "holder_count": 20_000,
        "organic_score": 80,
        "price_usd": 0.000001,
    }
    values.update(overrides)
    return CandidateEvidence(**values)


def _constraints(**overrides) -> DecisionConstraints:
    values = {
        "trade_amount_usd": 20,
        "max_trade_amount_usd": 25,
        "max_capital_at_risk_usd": 25,
        "risk_tolerance": "balanced",
        "as_of": NOW,
    }
    values.update(overrides)
    return DecisionConstraints(**values)


def test_complete_fresh_candidate_can_recommend_without_using_unit_price():
    cheap = evaluate_candidate(_complete_candidate(price_usd=0.000001), _constraints())
    expensive = evaluate_candidate(
        _complete_candidate(price_usd=50_000), _constraints()
    )

    assert cheap.action == "recommend"
    assert expensive.action == "recommend"
    assert cheap.score == expensive.score
    assert "单位价格不参与候选排名" in cheap.reasons


def test_missing_executable_evidence_defaults_to_observe_not_recommend():
    candidate = _complete_candidate(
        tradable=None,
        entry_price_impact_bps=None,
        exit_price_impact_bps=None,
        total_fee_bps=None,
    )

    decision = evaluate_candidate(candidate, _constraints())

    assert decision.action == "observe"
    assert decision.score is not None and decision.score <= 49
    assert {
        "tradable_route",
        "entry_price_impact_bps",
        "exit_price_impact_bps",
        "total_fee_bps",
    } <= set(decision.missing_evidence)


def test_stale_market_data_defaults_to_observe_and_requests_refresh():
    candidate = _complete_candidate(
        data_observed_at=NOW - timedelta(minutes=20),
    )

    decision = evaluate_candidate(
        candidate,
        _constraints(max_data_age_seconds=300),
    )

    assert decision.action == "observe"
    assert "fresh_market_data" in decision.missing_evidence
    assert any("重新查询" in warning for warning in decision.warnings)


def test_identity_authority_route_concentration_and_impact_are_hard_constraints():
    cases = [
        (_complete_candidate(mint="not-a-mint"), "mint"),
        (_complete_candidate(verified=False), "验证标记"),
        (_complete_candidate(tradable=False), "交易路由"),
        (_complete_candidate(mint_authority_disabled=False), "增发权限"),
        (_complete_candidate(freeze_authority_disabled=False), "冻结权限"),
        (_complete_candidate(liquidity_usd=0), "流动性数据为零"),
        (_complete_candidate(top_holders_percentage=60), "头部持仓"),
        (_complete_candidate(exit_price_impact_bps=250), "退出价格影响"),
    ]

    for candidate, expected in cases:
        decision = evaluate_candidate(candidate, _constraints())
        assert decision.action == "avoid"
        assert expected in " ".join(decision.warnings)


def test_trade_amount_above_user_limit_is_explicit_no_trade():
    decision = evaluate_candidate(
        _complete_candidate(),
        _constraints(trade_amount_usd=30, max_trade_amount_usd=20),
    )

    assert decision.action == "no_trade"
    assert "单笔上限" in " ".join(decision.warnings)


def test_future_data_timestamp_is_not_treated_as_fresh_evidence():
    decision = evaluate_candidate(
        _complete_candidate(data_observed_at=NOW + timedelta(minutes=5)),
        _constraints(),
    )

    assert decision.action == "observe"
    assert "valid_data_timestamp" in decision.missing_evidence
    assert "数据时钟" in " ".join(decision.warnings)


def test_dollar_execution_budget_is_applied_to_the_users_actual_amount():
    decision = evaluate_candidate(
        _complete_candidate(
            entry_price_impact_bps=80,
            exit_price_impact_bps=80,
            total_fee_bps=20,
        ),
        _constraints(
            trade_amount_usd=100,
            max_trade_amount_usd=200,
            max_capital_at_risk_usd=200,
            max_execution_cost_usd=1,
        ),
    )

    assert decision.action == "avoid"
    assert "美元预算" in " ".join(decision.warnings)


def test_liquidity_is_scored_relative_to_user_amount_without_magic_dollar_gate():
    deep = evaluate_candidate(
        _complete_candidate(liquidity_usd=2_000_000),
        _constraints(trade_amount_usd=20),
    )
    shallow = evaluate_candidate(
        _complete_candidate(liquidity_usd=2_000),
        _constraints(trade_amount_usd=20),
    )

    assert deep.action == "recommend"
    assert shallow.action in {"recommend", "observe"}
    assert deep.score is not None and shallow.score is not None
    assert deep.score > shallow.score
    assert any("不代表保证退出" in reason for reason in deep.reasons)


def test_complete_but_low_quality_candidate_stays_in_observe_layer():
    decision = evaluate_candidate(
        _complete_candidate(
            entry_price_impact_bps=120,
            exit_price_impact_bps=120,
            total_fee_bps=30,
            top_holders_percentage=34,
            data_observed_at=NOW - timedelta(seconds=290),
            technical_check_score=0,
        ),
        _constraints(),
    )

    assert decision.action == "observe"
    assert decision.missing_evidence == []
    assert "综合质量" in " ".join(decision.warnings)


def test_recommendation_set_ranks_decisions_and_supports_no_trade():
    ranked = evaluate_recommendations(
        [
            _complete_candidate(symbol="AVOID", mint="B" * 32, verified=False),
            _complete_candidate(symbol="BEST", mint="A" * 32),
            _complete_candidate(
                symbol="WATCH",
                mint="C" * 32,
                tradable=None,
                entry_price_impact_bps=None,
            ),
        ],
        _constraints(),
    )

    assert ranked.action == "recommend"
    assert [item.action for item in ranked.candidates] == [
        "recommend",
        "observe",
        "avoid",
    ]
    assert evaluate_recommendations([], _constraints()).action == "no_trade"


def test_actions_only_use_visible_non_excluded_candidates():
    decision = RecommendationDecision(
        action="recommend",
        summary="test",
        candidates=[
            _decision("GOOD", "A" * 32, "recommend", 90),
            _decision("WATCH", "B" * 32, "observe", 40),
            _decision("BAD", "C" * 32, "avoid", None),
            _decision("HIDDEN", "D" * 32, "recommend", 95),
        ],
    )

    actions = build_recommendation_actions(
        decision,
        visible_symbols=["GOOD", "WATCH", "BAD"],
    )
    blob = json.dumps(actions, ensure_ascii=False)

    assert "GOOD" in blob and "WATCH" in blob
    assert "BAD" not in blob
    assert "HIDDEN" not in blob
    assert "止损" not in blob
    assert all(action["id"] not in {"swap", "buy", "execute"} for action in actions)
    assert all("立即买" not in action.get("message", "") for action in actions)


def test_candidate_actions_bind_full_mints_and_confirmed_budget():
    good_mint = "A" * 32
    watch_mint = "B" * 32
    decision = RecommendationDecision(
        action="recommend",
        summary="test",
        user_trade_amount_usd=12.5,
        candidates=[
            _decision("GOOD", good_mint, "recommend", 90),
            _decision("WATCH", watch_mint, "observe", 40),
        ],
    )

    actions = build_recommendation_actions(
        decision,
        visible_symbols=["GOOD", "WATCH"],
    )
    compare = next(action for action in actions if action["id"] == "compare_candidates")
    inspect = next(action for action in actions if action["id"] == "inspect_candidate")

    assert "12.5 USDC" in compare["message"]
    assert "12.5 USDC" in compare["description"]
    assert good_mint in compare["message"] and watch_mint in compare["message"]
    assert good_mint in compare["description"] and watch_mint in compare["description"]
    assert "12.5 USDC" in inspect["message"]
    assert good_mint in inspect["message"] and good_mint in inspect["description"]
    assert not any(
        placeholder in json.dumps(actions, ensure_ascii=False)
        for placeholder in ("[代币名]", "[数量]", "[目标代币]", "我的金额", "某代币")
    )


def test_candidate_action_without_budget_is_explicitly_non_transactional():
    mint = "A" * 32
    decision = RecommendationDecision(
        action="observe",
        summary="test",
        candidates=[_decision("WATCH", mint, "observe", 40)],
    )

    actions = build_recommendation_actions(decision, visible_symbols=["WATCH"])
    inspect = next(action for action in actions if action["id"] == "inspect_candidate")

    assert mint in inspect["message"]
    assert "不要假设交易金额" in inspect["message"]
    assert "尚未确认交易金额" in inspect["description"]
    assert all(
        action["id"] not in {"swap", "buy", "sell", "execute"} for action in actions
    )


def test_candidate_action_with_invalid_mint_fails_closed_to_navigation():
    decision = RecommendationDecision(
        action="recommend",
        summary="test",
        candidates=[_decision("GOOD", "not-a-mint", "recommend", 90)],
    )

    actions = build_recommendation_actions(decision, visible_symbols=["GOOD"])

    assert actions == [
        {
            "id": "open_discover",
            "label": "✨ 打开发现资产",
            "kind": "navigate",
            "target": "discover",
        }
    ]


def test_model_prompts_delegate_clickable_actions_to_deterministic_backend():
    assert "不要在回答中输出「下一步你可以」" in TRADING_SYSTEM_PROMPT
    assert "界面动作由服务端" in TRADING_SYSTEM_PROMPT
    assert "不得输出 `[代币名]`、`[数量]`、`[目标代币]`" in TRADING_SYSTEM_PROMPT
    assert "任一字段缺失就不得声称交易已准备好" in TRADING_SYSTEM_PROMPT
    assert (
        "不要输出「下一步你可以」或任何可点击动作列表" in TRADING_REASONING_PROMPT_EXTRA
    )
    assert "供界面转换为点击操作" not in TRADING_REASONING_PROMPT_EXTRA


def test_all_excluded_candidates_produce_generic_refresh_not_positive_asset_action():
    decision = RecommendationDecision(
        action="no_trade",
        summary="test",
        candidates=[_decision("BAD", "C" * 32, "avoid", None)],
    )

    actions = build_recommendation_actions(decision, visible_symbols=["BAD"])

    assert actions[0]["id"] == "review_no_trade"
    assert "BAD" not in json.dumps(actions, ensure_ascii=False)


def test_runtime_ceiling_preserves_facts_but_removes_chinese_observe_buy_advice():
    decision = RecommendationDecision(
        action="observe",
        summary="证据不足。",
        candidates=[
            CandidateDecision(
                symbol="WATCH",
                mint="A" * 32,
                action="observe",
                score=40,
                missing_evidence=["exit_price_impact_bps", "fresh_market_data"],
                evaluated_at=NOW,
            )
        ],
    )

    reply = enforce_recommendation_reply(
        "WATCH 的流动性证据不完整，建议小额买入 WATCH。建议先补齐退出报价。",
        decision,
    )

    assert "流动性证据不完整" in reply
    assert "建议小额买入" not in reply
    assert "**WATCH**：观察" in reply
    assert "exit_price_impact_bps、fresh_market_data" in reply
    assert "不会因此自动下单或签名" in reply
    assert "不保证收益" in reply


def test_runtime_ceiling_keeps_negation_and_removes_later_english_positive_clause():
    decision = RecommendationDecision(
        action="no_trade",
        summary="候选触发排除约束。",
        candidates=[
            CandidateDecision(
                symbol="BAD",
                mint="B" * 32,
                action="avoid",
                warnings=["freeze authority is enabled"],
                evaluated_at=NOW,
            )
        ],
    )

    reply = enforce_recommendation_reply(
        "BAD has an enabled freeze authority, so I do not recommend buying BAD, "
        "but you should buy BAD now. The authority fact remains verifiable.",
        decision,
    )

    assert "do not recommend buying BAD" in reply
    assert "should buy BAD" not in reply
    assert "authority fact remains verifiable" in reply
    assert "**BAD**：避免" in reply


def test_no_trade_ceiling_blocks_generic_recommendation_of_another_asset():
    decision = RecommendationDecision(
        action="no_trade",
        summary="用户预算不满足。",
        candidates=[
            CandidateDecision(
                symbol="WATCH",
                mint="A" * 32,
                action="no_trade",
                warnings=["交易金额超过用户确认的单笔上限"],
                evaluated_at=NOW,
            )
        ],
    )

    reply = enforce_recommendation_reply(
        "WATCH 超出你的单笔预算。You should buy SOL instead. 当前可用预算需重新确认。",
        decision,
    )
    actions = build_recommendation_actions(decision, visible_symbols=["WATCH"])

    assert "buy SOL" not in reply
    assert "当前可用预算需重新确认" in reply
    assert actions == [
        {
            "id": "review_no_trade",
            "label": "✨ 查看不交易原因",
            "kind": "message",
            "message": "请按结构化决策说明当前不交易结论触发的约束和缺失证据",
        }
    ]


def test_runtime_ceiling_allows_positive_advice_for_recommend_candidate():
    decision = RecommendationDecision(
        action="recommend",
        summary="通过当前约束。",
        candidates=[_decision("GOOD", "A" * 32, "recommend", 88)],
    )

    reply = enforce_recommendation_reply(
        "可以小额买入 GOOD，但仍要复核实时报价。", decision
    )

    assert "可以小额买入 GOOD" in reply
    assert "**GOOD**：推荐复核" in reply


def test_runtime_ceiling_preserves_chinese_negative_buy_sentence():
    decision = RecommendationDecision(
        action="observe",
        summary="证据不足。",
        candidates=[_decision("WATCH", "A" * 32, "observe", 40)],
    )

    reply = enforce_recommendation_reply("当前不建议买入 WATCH，请继续观察。", decision)

    assert "不建议买入 WATCH" in reply


def test_candidate_no_trade_has_precedence_over_another_recommendation():
    decision = recommendation_from_decisions(
        [
            _decision("GOOD", "A" * 32, "recommend", 88),
            _decision("LIMIT", "B" * 32, "no_trade", None),
        ]
    )

    assert decision is not None
    assert decision.action == "no_trade"
    rendered = enforce_recommendation_reply(
        "GOOD should be bought now. LIMIT 超出预算。",
        decision,
    )
    assert "should be bought" not in rendered
    assert "**GOOD**：不交易（整体预算/交易约束已覆盖候选层级）" in rendered


def test_runtime_ceiling_removes_auto_execution_and_profit_guarantees_even_for_recommend():
    decision = RecommendationDecision(
        action="recommend",
        summary="通过当前约束。",
        candidates=[_decision("GOOD", "A" * 32, "recommend", 88)],
    )

    reply = enforce_recommendation_reply(
        "GOOD 的当前报价证据完整。系统已自动下单。这笔交易保证收益。",
        decision,
    )

    assert "报价证据完整" in reply
    assert "已自动下单" not in reply
    assert "这笔交易保证收益" not in reply
    assert "不会因此自动下单或签名" in reply
    assert "不保证收益" in reply


def test_discovery_tool_exposes_structured_observation_when_quotes_are_missing(
    monkeypatch,
):
    tool = DiscoverSolanaAssetsTool()
    monkeypatch.setattr(tool, "_get", lambda _path, _params=None: [_jupiter_token()])

    payload = json.loads(
        tool.run(
            {
                "limit": 1,
                "trade_amount_usd": 20,
                "max_trade_amount_usd": 25,
            }
        )
    )

    assert payload["recommendation"]["action"] == "observe"
    assert payload["candidates"][0]["decision"]["action"] == "observe"
    assert "tradable_route" in payload["candidates"][0]["decision"]["missing_evidence"]
    assert "单位价格不参与排名" in payload["disclaimer"]


def test_compare_tool_uses_same_structured_contract(monkeypatch):
    tool = CompareSolanaTokensTool()
    monkeypatch.setattr(
        tool,
        "_get",
        lambda _path, _params=None: [
            _jupiter_token(mint="A" * 32, symbol="AAA"),
            _jupiter_token(mint="B" * 32, symbol="BBB"),
        ],
    )

    payload = json.loads(tool.run({"mints": f"{'A' * 32},{'B' * 32}"}))

    assert payload["recommendation"]["action"] == "observe"
    assert {item["decision"]["action"] for item in payload["tokens"]} == {"observe"}
    assert "单位价格" in payload["disclaimer"]


def test_chat_actions_consume_trusted_decisions_and_exclude_avoid_candidates():
    observe = _decision("WATCH", "A" * 32, "observe", 42)
    avoid = _decision("BAD", "B" * 32, "avoid", None)
    refs = trusted_asset_refs_from_tool_result(
        "discover_solana_assets",
        json.dumps(
            {
                "candidates": [
                    {
                        "symbol": "WATCH",
                        "mint": "A" * 32,
                        "decision": observe.model_dump(mode="json"),
                    },
                    {
                        "symbol": "BAD",
                        "mint": "B" * 32,
                        "decision": avoid.model_dump(mode="json"),
                    },
                ]
            }
        ),
    )

    actions = build_safe_follow_up_actions(
        user_message="筛选候选",
        assistant_reply="WATCH 可以继续观察；BAD 已排除。",
        intent_name="asset_discovery",
        asset_refs=refs,
    )
    blob = json.dumps(actions, ensure_ascii=False)

    assert actions[0]["id"] == "inspect_candidate"
    assert "补齐 WATCH 数据" in actions[0]["label"]
    assert "BAD" not in blob


def test_compare_chat_actions_use_same_non_excluded_decision_contract():
    recommend = _decision("GOOD", "A" * 32, "recommend", 88)
    avoid = _decision("BAD", "B" * 32, "avoid", None)
    refs = trusted_asset_refs_from_tool_result(
        "compare_solana_tokens",
        json.dumps(
            {
                "tokens": [
                    {
                        "symbol": "GOOD",
                        "mint": "A" * 32,
                        "decision": recommend.model_dump(mode="json"),
                    },
                    {
                        "symbol": "BAD",
                        "mint": "B" * 32,
                        "decision": avoid.model_dump(mode="json"),
                    },
                ]
            }
        ),
    )

    actions = build_safe_follow_up_actions(
        user_message="比较 GOOD 和 BAD 的风险",
        assistant_reply="GOOD 满足当前约束；BAD 因权限风险排除。",
        intent_name="risk_research",
        asset_refs=refs,
    )
    blob = json.dumps(actions, ensure_ascii=False)

    assert "复核 GOOD 实时证据" in actions[0]["label"]
    assert "A" * 32 in actions[0]["message"]
    assert "A" * 32 in actions[0]["description"]
    assert "BAD" not in blob


def _decision(
    symbol: str,
    mint: str,
    action: str,
    score: float | None,
) -> CandidateDecision:
    return CandidateDecision(
        symbol=symbol,
        mint=mint,
        action=action,
        score=score,
        evaluated_at=NOW,
    )


def _jupiter_token(*, mint: str = "A" * 32, symbol: str = "GOOD") -> dict:
    return {
        "id": mint,
        "symbol": symbol,
        "name": symbol.title(),
        "decimals": 6,
        "isVerified": True,
        "usdPrice": 0.000001,
        "liquidity": 2_000_000,
        "holderCount": 20_000,
        "organicScore": 90,
        "audit": {
            "mintAuthorityDisabled": True,
            "freezeAuthorityDisabled": True,
            "topHoldersPercentage": 10,
        },
    }
