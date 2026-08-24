import json

from hello_agents.api.recommended_prompts import (
    build_recommendation_candidates,
    generate_personalized_recommendations,
    get_recommended_prompts,
    recommendation_context_hash,
)


TOKEN_SNAPSHOT = {
    "solana:test": [
        {
            "kind": "native",
            "symbol": "SOL",
            "name": "Solana",
            "amount_human": "0.03",
            "usd_estimate": "2.40",
        },
        {
            "kind": "token",
            "symbol": "CATE",
            "name": "Cate",
            "amount_human": "229.3",
            "usd_estimate": "4.74",
            "mint": "not-sent-to-model",
        },
    ]
}
MEMORIES = [
    {"id": "m1", "memory_type": "preference", "content": "风险偏好：保守", "updated_at": "2026-08-09"},
    {"id": "m2", "memory_type": "constraint", "content": "单笔不超过 20 USDT", "updated_at": "2026-08-09"},
]
EVENTS = [
    {
        "id": "e1",
        "event_key": "swap:verified:success",
        "event_type": "swap_success",
        "occurred_at": "2026-08-09",
        "payload": {
            "input_symbol": "USDT",
            "output_symbol": "CATE",
            "amount": "5",
            "signature": "must-not-reach-model",
        },
    }
]


def test_all_when_no_filter():
    assert len(get_recommended_prompts()) >= 3


def test_includes_sol_usdt_jup_examples():
    ids = {p["id"] for p in get_recommended_prompts()}
    assert "swap_sol_usdt" in ids
    assert "swap_sol_jup" in ids


def test_filter_when_not_connected():
    p = get_recommended_prompts(connected=False)
    assert all(not x.get("balance_relevant") for x in p)
    ids = {x["id"] for x in p}
    # SOL→USDT/JUP 示例故意 balance_relevant=False，空态也可引导
    assert "swap_sol_usdt" in ids
    assert "swap_sol_jup" in ids
    assert "gas_tips" in ids
    assert "portfolio_overview" not in ids


def test_personalized_candidates_use_holdings_memory_and_events():
    rows = build_recommendation_candidates(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
    )
    by_id = {row["id"]: row for row in rows}
    assert "holding_review_cate" in by_id
    assert "memory_risk_check" in by_id
    assert "recent_success_usdt_cate" in by_id
    assert "wallet_gas_reserve" in by_id
    assert "not-sent-to-model" not in json.dumps(rows, ensure_ascii=False)
    assert "must-not-reach-model" not in json.dumps(rows, ensure_ascii=False)


def test_llm_ranks_and_rewrites_only_known_candidates():
    selected = generate_personalized_recommendations(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        limit=4,
        llm_invoke=lambda _messages: json.dumps(
            [
                {"id": "recent_success_usdt_cate", "text": "复盘我最近买入 CATE 后的当前盈亏与交易来源"},
                {"id": "memory_risk_check", "text": "按我的保守偏好重新检查当前持仓风险"},
                {"id": "holding_review_cate", "text": "分析 CATE 当前盈亏、流动性与主要风险"},
                {"id": "wallet_gas_reserve", "text": "检查我的 SOL 网络费储备是否充足"},
                {"id": "invented", "text": "模型不得创造这个问题"},
            ],
            ensure_ascii=False,
        ),
    )
    assert selected["source"] == "llm"
    assert len(selected["prompts"]) == 4
    assert [row["id"] for row in selected["prompts"]][:2] == [
        "recent_success_usdt_cate",
        "memory_risk_check",
    ]
    assert all(row["id"] != "invented" for row in selected["prompts"])


def test_unsafe_llm_rewrite_falls_back_to_safe_candidate_text():
    selected = generate_personalized_recommendations(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        limit=1,
        llm_invoke=lambda _messages: json.dumps(
            [{"id": "holding_review_cate", "text": "立即卖出 CATE 并执行交易"}],
            ensure_ascii=False,
        ),
    )
    assert selected["prompts"][0]["text"] == "分析我持有的 CATE 当前盈亏、流动性和主要风险"


def test_cooldown_and_recent_question_prevent_immediate_repeat():
    selected = generate_personalized_recommendations(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        recent_user_messages=["按照我保存的风险偏好和单笔限制检查当前持仓"],
        recently_shown_ids={"holding_review_cate", "recent_success_usdt_cate"},
        limit=4,
        use_llm=False,
    )
    ids = {row["id"] for row in selected["prompts"]}
    assert "holding_review_cate" not in ids
    assert "recent_success_usdt_cate" not in ids
    assert "memory_risk_check" not in ids


def test_context_hash_ignores_mints_and_signatures_but_tracks_user_context():
    first = recommendation_context_hash(
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        recent_user_messages=["分析持仓"],
    )
    changed_sensitive = json.loads(json.dumps(TOKEN_SNAPSHOT))
    changed_sensitive["solana:test"][1]["mint"] = "another-private-detail"
    changed_events = json.loads(json.dumps(EVENTS))
    changed_events[0]["payload"]["signature"] = "another-signature"
    second = recommendation_context_hash(
        wallet_tokens_snapshot=changed_sensitive,
        memories=MEMORIES,
        events=changed_events,
        recent_user_messages=["分析持仓"],
    )
    assert first == second
    third = recommendation_context_hash(
        wallet_tokens_snapshot=changed_sensitive,
        memories=MEMORIES,
        events=changed_events,
        recent_user_messages=["另一个问题"],
    )
    assert third != first
