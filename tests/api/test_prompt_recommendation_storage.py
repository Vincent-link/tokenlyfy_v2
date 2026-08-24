from hello_agents.api.trading_storage import TradingStorage


def test_prompt_cache_and_impression_cooldown(tmp_path):
    storage = TradingStorage(str(tmp_path / "prompts.db"), migrate_json=False)
    user_id = "addr_sol_test"
    prompts = [{"id": "holding_review_cate", "text": "分析 CATE"}]

    storage.set_prompt_recommendation_cache(
        user_id,
        "ctx-1",
        prompts,
        source="llm",
        created_at="2026-08-09T00:00:00+00:00",
        expires_at="2026-08-09T01:00:00+00:00",
    )
    cached = storage.get_prompt_recommendation_cache(
        user_id,
        "ctx-1",
        now="2026-08-09T00:30:00+00:00",
    )
    assert cached
    assert cached["prompts"] == prompts
    assert cached["source"] == "llm"
    assert storage.get_prompt_recommendation_cache(
        user_id,
        "ctx-1",
        now="2026-08-09T02:00:00+00:00",
    ) is None

    storage.record_prompt_impressions(
        user_id,
        ["holding_review_cate", "wallet_gas_reserve", "holding_review_cate"],
        shown_at="2026-08-09T00:10:00+00:00",
    )
    assert set(storage.list_recent_prompt_ids(user_id, "2026-08-08T00:00:00+00:00")) == {
        "holding_review_cate",
        "wallet_gas_reserve",
    }
    assert storage.list_recent_prompt_ids(user_id, "2026-08-10T00:00:00+00:00") == []
