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


def test_concurrent_refreshes_get_separate_batches_and_user_histories(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from hello_agents.api.recommended_prompts import get_recommended_prompts

    storage = TradingStorage(str(tmp_path / "rotation.db"), migrate_json=False)
    pool = get_recommended_prompts(connected=True)

    def take(user="alice"):
        return storage.take_prompt_recommendation_batch(user, pool, since="2020-01-01")

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = list(executor.map(lambda _: take(), range(2)))
    first_ids = {row["id"] for row in first}
    second_ids = {row["id"] for row in second}
    assert len(first_ids) == len(second_ids) == 10
    assert not first_ids & second_ids
    assert {row["id"] for row in take("bob")} in [first_ids, second_ids]
