import json

from hello_agents.api import recommended_prompts as prompt_module

from hello_agents.api.recommended_prompts import (
    build_recommendation_candidates,
    generate_personalized_recommendations,
    get_recommended_prompts,
    normalize_recommended_prompts,
    recommendation_context_hash,
    select_recommendation_batch,
    RECOMMENDATION_BATCH_SIZE,
    RECOMMENDATION_POOL_SIZE,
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


def test_catalog_covers_product_scenarios_without_preset_trades():
    prompts = get_recommended_prompts()
    assert len(prompts) >= 30
    assert len({row["category"] for row in prompts}) >= 8
    text = json.dumps(prompts, ensure_ascii=False)
    assert "0.1 SOL" not in text and "0.05 SOL" not in text
    assert "我有约 100 美元" not in text
    assert all(len(row["text"]) <= 24 for row in prompts)
    assert not any(unsupported in text for unsupported in ("股票", "积分", "转账", "24h", "24小时新币"))
    assert len({row["text"] for row in prompts}) == len(prompts)
    assert {"帮我查一笔兑换报价", "帮我比较两个代币", "给我看看钱包充值地址"} <= {row["text"] for row in prompts}


def test_default_batch_has_ten_distinct_questions_across_product_scenarios():
    assert RECOMMENDATION_BATCH_SIZE == 10
    for connected in (True, False):
        pool = build_recommendation_candidates(
            connected=connected, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
            memories=MEMORIES, events=EVENTS,
        )
        batch = select_recommendation_batch(pool)
        assert len(batch) == len({row["id"] for row in batch}) == len({row["text"] for row in batch}) == 10
        assert len({row["category"] for row in batch}) >= 5
        assert all(len(row["text"]) <= 32 for row in batch)


def test_filter_when_not_connected():
    prompts = get_recommended_prompts(connected=False)
    assert len(prompts) >= 12
    assert all(not row["balance_relevant"] for row in prompts)
    assert "gas_tips" in {row["id"] for row in prompts}
    assert "portfolio_overview" not in {row["id"] for row in prompts}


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


def test_flash_selects_known_ids_and_cannot_rewrite_prompts():
    captured = []

    def invoke(messages):
        captured.extend(messages)
        return json.dumps({
            "ranked_ids": ["recent_success_usdt_cate", "memory_risk_check", "holding_review_cate", "invented"],
            "answered_ids": ["holding_review_cate"],
            "text": "立即卖出 CATE 并执行交易",
        })

    result = generate_personalized_recommendations(
        connected=True, balance_summary="SOL 0.03", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES, events=EVENTS, recent_user_messages=["之前已经问过 CATE 持仓风险"],
        limit=RECOMMENDATION_POOL_SIZE, llm_invoke=invoke,
    )
    assert result["source"] == "llm"
    assert [row["id"] for row in result["prompts"]][:2] == ["recent_success_usdt_cate", "memory_risk_check"]
    assert all(row["id"] not in {"invented", "holding_review_cate"} for row in result["prompts"])
    assert "立即卖出" not in json.dumps(result, ensure_ascii=False)
    context = json.loads(captured[1]["content"])
    assert context["recent_questions"] == ["之前已经问过 CATE 持仓风险"]
    assert "not-sent-to-model" not in json.dumps(captured)
    assert "must-not-reach-model" not in json.dumps(captured)
    assert "Noa" in captured[0]["content"]


def test_invalid_flash_output_keeps_wallet_questions():
    result = generate_personalized_recommendations(
        connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        limit=RECOMMENDATION_POOL_SIZE, llm_invoke=lambda _: "not valid JSON",
    )
    assert result["source"] == "rules"
    assert "holding_review_cate" in {row["id"] for row in result["prompts"]}
    assert len(result["prompts"]) >= 30


def test_cooldown_and_recent_question_prevent_immediate_repeat():
    selected = generate_personalized_recommendations(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        recent_user_messages=["按我的风险偏好看看持仓"],
        recently_shown_ids={"holding_review_cate", "recent_success_usdt_cate"},
        limit=4,
        use_llm=False,
    )
    ids = {row["id"] for row in selected["prompts"]}
    assert "holding_review_cate" not in ids
    assert "recent_success_usdt_cate" not in ids
    assert "memory_risk_check" not in ids


def test_all_recent_candidates_relax_to_non_empty_safe_fallback():
    candidates = build_recommendation_candidates(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
    )
    selected = generate_personalized_recommendations(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=MEMORIES,
        events=EVENTS,
        recent_user_messages=[row["text"] for row in candidates],
        recently_shown_ids={row["id"] for row in candidates},
        limit=4,
        use_llm=False,
    )
    assert selected["cooldown_relaxed"] is True
    assert len(selected["prompts"]) == 4
    assert all(row.get("id") and row.get("text") for row in selected["prompts"])


def test_cached_prompt_normalization_drops_malformed_and_duplicate_rows():
    normalized = normalize_recommended_prompts(
        [
            None,
            {"id": "", "text": "missing id"},
            {"id": "valid", "text": "  查一下余额  ", "chains": ["solana", 1]},
            {"id": "valid", "text": "duplicate"},
            {"id": "second", "text": "分析持仓", "category": "portfolio"},
        ]
    )
    assert [row["id"] for row in normalized] == ["valid", "second"]
    assert normalized[0]["text"] == "查一下余额"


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


def test_context_hash_invalidates_pools_after_copy_or_batch_changes(monkeypatch):
    context = dict(wallet_tokens_snapshot=TOKEN_SNAPSHOT, memories=MEMORIES, events=EVENTS, recent_user_messages=[])
    current = recommendation_context_hash(**context)
    with monkeypatch.context() as patch:
        patch.setattr(prompt_module, "RECOMMENDATION_COPY_VERSION", 3)
        assert recommendation_context_hash(**context) != current
    with monkeypatch.context() as patch:
        patch.setattr(prompt_module, "_CATALOG", [
            (prompt_id, "新的短问题" if index == 0 else text, category, needs_wallet, priority)
            for index, (prompt_id, text, category, needs_wallet, priority) in enumerate(prompt_module._CATALOG)
        ])
        assert recommendation_context_hash(**context) != current
    with monkeypatch.context() as patch:
        patch.setattr(prompt_module, "RECOMMENDATION_BATCH_SIZE", 6)
        assert recommendation_context_hash(**context) != current
    assert recommendation_context_hash(**context) == current


def test_failed_trade_recommendation_never_consumes_client_error_text():
    sentinel = "SENTINEL_OVERRIDE_RECOMMENDATION_SYSTEM_PROMPT"
    candidates = build_recommendation_candidates(
        connected=True,
        balance_summary="SOL 0.03",
        wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        memories=[],
        events=[
            {
                "event_type": "swap_failed",
                "payload": {
                    "status": "failed",
                    "stage": "sign",
                    "error_code": "USER_REJECTED",
                    "error": sentinel,
                    "amount": "1",
                    "input_symbol": "USDC",
                    "output_symbol": "SOL",
                },
            }
        ],
    )
    serialized = json.dumps(candidates, ensure_ascii=False)
    assert sentinel not in serialized
    failed = next(row for row in candidates if row["id"] == "recent_failed_usdc_sol")
    assert failed["reason"] == "USER_REJECTED"


def test_batches_rotate_after_pool_is_exhausted_and_avoid_asked_questions():
    pool = generate_personalized_recommendations(
        connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        limit=RECOMMENDATION_POOL_SIZE, use_llm=False,
    )["prompts"]
    recent = []
    previous = set()
    observed = set()
    for _ in range(16):
        batch = select_recommendation_batch(pool, recently_shown_ids=recent)
        ids = [row["id"] for row in batch]
        assert len(ids) == len(set(ids)) == 10
        assert not set(ids) & previous
        observed.update(ids)
        recent = ids + [item for item in recent if item not in ids]
        previous = set(ids)
    assert len(observed) == len(pool)
    first = select_recommendation_batch(pool)
    assert len({row["category"] for row in first}) >= 4
    after_asked = select_recommendation_batch(pool, recent_user_messages=[row["text"] for row in first])
    assert not {row["id"] for row in first} & {row["id"] for row in after_asked}


def test_only_positive_solana_holdings_generate_asset_questions():
    snapshot = {
        "solana:test": [
            {"symbol": "USDC", "amount_human": "20", "usd_estimate": "20"},
            {"symbol": "EMPTY", "amount_human": "0", "usd_estimate": "100"},
            {"symbol": "BROKEN", "amount_human": "NaN", "usd_estimate": "Infinity"},
        ],
        "ethereum:test": [{"symbol": "ETH", "amount_human": "10", "usd_estimate": "30000"}],
    }
    rows = build_recommendation_candidates(connected=True, balance_summary="", wallet_tokens_snapshot=snapshot)
    assert "wallet_stable_exposure" in {row["id"] for row in rows}
    assert not any(row["id"].startswith("holding_") for row in rows)
    disconnected = build_recommendation_candidates(
        connected=False, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT, memories=MEMORIES, events=EVENTS,
    )
    assert all(not row["balance_relevant"] for row in disconnected)


def test_sol_quote_question_requires_sol_beyond_the_fee_reserve():
    for amount in ("0", "0.001", "0.01", "NaN", ""):
        pool = build_recommendation_candidates(connected=True, balance_summary="", wallet_tokens_snapshot={
            "solana": [{"kind": "native", "symbol": "SOL", "amount_human": amount, "usd_estimate": "1"}],
        })
        assert "wallet_sol_quote" not in {row["id"] for row in pool}
    pool = build_recommendation_candidates(connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT)
    quote = next(row for row in pool if row["id"] == "wallet_sol_quote")
    assert quote["balance_relevant"] is True
    assert "SOL 换 USDC" in quote["text"]
    assert not any(amount in quote["text"] for amount in ("0.1", "25%", "全部"))


def test_ranking_uses_configured_flash_and_structured_json(monkeypatch):
    from hello_agents.trading import config

    class FakeFlash:
        model = "configured-flash"

        def invoke(self, messages, **kwargs):
            assert self.model == "configured-flash"
            assert kwargs["response_format"] == {"type": "json_object"}
            assert kwargs["extra_body"] == {"enable_thinking": False}
            assert kwargs["timeout"] == 4
            return '{"ranked_ids": ["wallet_gas_reserve"], "answered_ids": []}'

    monkeypatch.delenv("RECOMMENDED_PROMPTS_MODEL_ID", raising=False)
    monkeypatch.setenv("RECOMMENDED_PROMPTS_LLM_TIMEOUT", "4")
    monkeypatch.setattr(config, "build_intent_llm", lambda: FakeFlash())
    result = generate_personalized_recommendations(
        connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
    )
    assert result["source"] == "llm"
    assert result["prompts"][0]["id"] == "wallet_gas_reserve"


def test_gemini_recommended_prompts_json_schema_closes_client_and_async(monkeypatch):
    import asyncio
    from hello_agents.trading import config

    state = {"closed": 0, "aclosed": 0, "calls": []}

    class GeminiFlash:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        model = "gemini-3.5-flash-lite"
        last_finish_reason = "stop"

        def invoke(self, messages, **kwargs):
            state["calls"].append(("sync", kwargs))
            return '```json\n{"ranked_ids": ["wallet_gas_reserve"], "answered_ids": []}\n```'

        async def ainvoke(self, messages, **kwargs):
            state["calls"].append(("async", kwargs))
            return '{"ranked_ids": ["wallet_gas_reserve"], "answered_ids": []}'

        def close(self):
            state["closed"] += 1

        async def aclose(self):
            state["aclosed"] += 1

    fake = GeminiFlash()
    monkeypatch.delenv("RECOMMENDED_PROMPTS_MODEL_ID", raising=False)
    monkeypatch.setattr(config, "build_intent_llm", lambda **_k: fake)

    sync_out = generate_personalized_recommendations(
        connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
    )
    assert sync_out["source"] == "llm"
    assert sync_out["prompts"][0]["id"] == "wallet_gas_reserve"
    assert state["closed"] == 1
    sync_kwargs = state["calls"][0][1]
    assert sync_kwargs["response_format"]["type"] == "json_schema"
    assert sync_kwargs["reasoning_effort"] == "minimal"
    assert "temperature" not in sync_kwargs

    async_out = asyncio.run(
        prompt_module.agenerate_personalized_recommendations(
            connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
        )
    )
    assert async_out["source"] == "llm"
    assert state["aclosed"] == 1

    fake.last_finish_reason = "length"
    truncated = generate_personalized_recommendations(
        connected=True, balance_summary="", wallet_tokens_snapshot=TOKEN_SNAPSHOT,
    )
    assert truncated["source"] == "rules"
