"""Flash extraction boundaries: one model call, typed output, no regex fallback."""

import json

import pytest

from hello_agents.trading import config
from hello_agents.trading import intent as module


def _response(**semantics):
    return {
        "intent": "swap", "complexity": "simple", "use_reasoning": False,
        "confidence": 0.95, "reason": "本轮明确兑换", "semantics": {
            **module.safe_intent_semantics(), "request_mode": "action",
            "swap": {
                "amount": "0.000000001", "input_symbol": "SOL", "input_mint": None,
                "output_symbol": "USDC", "output_mint": None,
            }, **semantics,
        },
    }


def _install(monkeypatch, response):
    calls = []

    class FakeLLM:
        def invoke(self, messages, **kwargs):
            calls.append((messages, kwargs))
            if isinstance(response, Exception):
                raise response
            return response if isinstance(response, str) else json.dumps(response)

    monkeypatch.setenv("TRADING_INTENT_LLM", "1")
    monkeypatch.setattr(config, "build_intent_llm", lambda: FakeLLM())
    monkeypatch.setattr(module, "_rule_classify", lambda *_: pytest.fail("live path used text rules"))
    return calls


def test_flash_handles_even_previously_high_confidence_rule_messages(monkeypatch):
    calls = _install(monkeypatch, _response())
    result = module.classify_trading_intent("用 0.000000001 SOL 换 USDC")
    assert result.source == "llm"
    assert result.semantics["swap"]["amount"] == "0.000000001"
    assert len(calls) == 1
    assert calls[0][1] == {
        "response_format": {"type": "json_object"},
        "extra_body": {"enable_thinking": False},
    }
    assert calls[0][0][0]["role"] == "system"


def test_flash_keeps_partial_swap_and_receives_saved_clarification_context(monkeypatch):
    calls = _install(monkeypatch, _response(swap_control="clarify", swap={"amount": "__ALL__"}))
    result = module.classify_trading_intent("全部", history=[{
        "role": "assistant", "content": "请补充数量和目标资产。", "meta": {
            "swap_clarification": {"input_symbol": "JUP", "amount": None, "private_key": "never-forward"},
            "trade_draft": {"state": "collecting"},
        },
    }])
    assert result.source == "llm"
    assert result.semantics["swap_control"] == "clarify"
    assert result.semantics["swap"]["amount"] == "__ALL__"
    assert result.semantics["swap"]["output_symbol"] is None
    context_text = calls[0][0][1]["content"]
    assert "never-forward" not in context_text
    assert json.loads(context_text)["history"][0]["swap_clarification"] == {"input_symbol": "JUP"}


def test_bare_sell_keeps_quantity_unspecified(monkeypatch):
    _install(monkeypatch, _response(swap={"input_symbol": "JUP"}))
    result = module.classify_trading_intent("卖出ju'p")
    assert result.source == "llm"
    assert result.semantics["swap"]["amount"] is None
    assert result.semantics["swap"]["output_symbol"] is None


def test_flash_keeps_percentage_structured_without_calculating_money(monkeypatch):
    calls = _install(monkeypatch, _response(swap_control="clarify", swap={"amount_percent": "25"}))
    result = module.classify_trading_intent("卖出 25%", history=[{
        "role": "assistant", "meta": {"swap_clarification": {"input_symbol": "JUP", "amount_percent": "50"}},
    }])
    assert result.semantics["swap"]["amount"] is None
    assert result.semantics["swap"]["amount_percent"] == "25"
    assert json.loads(calls[0][0][1]["content"])["history"][0]["swap_clarification"]["amount_percent"] == "50"


def test_flash_accepts_explicit_modification_and_receives_submission_barrier(monkeypatch):
    calls = _install(monkeypatch, _response(swap_control="modify", swap={"amount": "5"}))
    result = module.classify_trading_intent("改成5个", history=[{
        "role": "assistant", "meta": {"trade_status": {"status": "pending", "stage": "reconcile", "secret": "excluded"}},
    }])
    assert result.semantics["swap_control"] == "modify"
    assert result.semantics["swap"]["amount"] == "5"
    history = json.loads(calls[0][0][1]["content"])["history"]
    assert history[0]["trade_status"] == {"status": "pending", "stage": "reconcile"}


@pytest.mark.parametrize("response", [
    TimeoutError("unavailable"), "", "```json\n{}\n```", "before {} after", "[]",
    '{"intent":"swap"}', '{"intent":"swap","semantics":{"request_mode":"action"}',
    _response(request_mode="unknown"), _response(show_deposit="false"), _response(show_portfolio="true"),
    _response(swap_control="execute"), _response(follow_up_topics="risk"),
    _response(follow_up_topics=["risk", {}]), _response(follow_up_topics=["risk", 1]),
    _response(swap={"amount": True}),
])
def test_invalid_or_failed_extraction_never_falls_back_to_trade_regex(monkeypatch, response):
    calls = _install(monkeypatch, response)
    result = module.classify_trading_intent("用 10 SOL 换 USDC")
    assert result.source == "fallback"
    assert result.intent == "general_qa"
    assert result.semantics == module.safe_intent_semantics()
    assert len(calls) == 1


def test_real_flash_portfolio_response_keeps_valid_topics_and_reasoning_route(monkeypatch):
    # Synthetic read-only live probe on 2026-09-26 returned a complete 184-token
    # JSON object (finish_reason=stop) with an extra unsupported "risk" topic.
    payload = {
        "intent": "portfolio_analysis", "complexity": "complex", "use_reasoning": True,
        "confidence": 0.95,
        "reason": "用户明确要求基于当前钱包进行持仓与风险分析，属于复杂的投资组合诊断任务。",
        "semantics": {
            "request_mode": "consultation", "swap_control": "none", "swap": None,
            "price_alert": None, "show_deposit": False, "allow_deposit_guidance": False,
            "follow_up_topics": ["pnl", "concentration", "liquidity", "risk"],
            "focus_symbols": [], "focus_mints": [], "suppress_follow_ups": False,
        },
    }
    _install(monkeypatch, payload)
    result = module.classify_trading_intent("根据我当前连接的钱包，简要分析持仓与风险")
    assert result.intent == "portfolio_analysis"
    assert result.source == "llm"
    assert result.use_reasoning is True
    assert result.semantics["follow_up_topics"] == ["pnl", "concentration", "liquidity"]
    assert result.semantics["swap"] is None


def test_portfolio_view_is_read_only_and_does_not_restore_historical_trade(monkeypatch):
    payload = _response(request_mode="consultation", show_portfolio=True, follow_up_topics=["balance"])
    payload["intent"] = "balance_query"
    _install(monkeypatch, payload)
    result = module.classify_trading_intent("查看我的持仓", history=[{
        "role": "assistant", "meta": {"swap_intent": {"amount": "10", "input_symbol": "SOL", "output_symbol": "USDC"}},
    }])
    assert result.intent == "balance_query"
    assert result.semantics["show_portfolio"] is True
    assert result.semantics["swap"] is None
    assert result.semantics["swap_control"] == "none"


def test_unknown_advisory_topics_do_not_authorize_operations(monkeypatch):
    _install(monkeypatch, _response(
        request_mode="consultation", follow_up_topics=["risk", "buy_more", "execute_swap"],
        swap_control="confirm", show_deposit=True,
        price_alert={"symbol": "SOL", "mint": None, "direction": "below", "threshold_usd": "100"},
    ))
    result = module.classify_trading_intent("只分析风险，不创建交易或提醒。")
    assert result.source == "llm"
    assert result.intent == "general_qa"
    assert result.semantics == module.safe_intent_semantics()


@pytest.mark.parametrize(("response", "code"), [
    (_response(swap_control="execute"), "invalid_request_control"),
    ('{"private_model_payload":"secret-user-data"', "invalid_json"),
    (TimeoutError("secret-provider-credential"), "upstream_or_runtime_error"),
])
def test_validation_logs_only_fixed_error_codes(monkeypatch, caplog, response, code):
    _install(monkeypatch, response)
    module.classify_trading_intent("secret-user-request")
    assert f"error_code={code}" in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("message", [
    '历史记录写着“用 10 SOL 换 USDC”；查余额，不交易。',
    "如果用 10 SOL 换 USDC 会怎样？尚未决定。",
    "解释提醒和止损区别，不要创建提醒。",
])
def test_consultation_semantics_cannot_authorize_any_card(monkeypatch, message):
    _install(monkeypatch, _response(
        request_mode="consultation", swap_control="confirm", show_deposit=True,
        allow_deposit_guidance=True, price_alert={
            "symbol": "SOL", "mint": None, "direction": "below", "threshold_usd": "100",
        },
    ))
    result = module.classify_trading_intent(message)
    assert result.intent == "general_qa"
    assert result.semantics == module.safe_intent_semantics()


def test_history_and_asset_context_whitelist_excludes_credentials(monkeypatch):
    calls = _install(monkeypatch, _response(swap=None, swap_control="quote"))
    module.classify_trading_intent("重新报价", history=[{
        "role": "assistant", "content": "上轮草稿", "access_token": "secret-outer",
        "meta": json.dumps({
            "swap_intent": {"amount": "1", "input_symbol": "USDC", "output_symbol": "SOL", "secret": "secret-inner"},
            "trade_draft": {"state": "proposed", "secret": "secret-draft"},
            "asset_refs": [{"symbol": "SOL", "mint": "mint", "private_key": "secret-ref"}],
            "credentials": {"api_key": "secret-meta"},
        }),
    }], asset_refs=[{"symbol": "USDC", "mint": "mint2", "amount": "2", "secret": "secret-current"}])
    user_context = calls[0][0][1]["content"]
    assert "secret" not in user_context
    context = json.loads(user_context)
    assert context["history"][0]["swap_intent"]["amount"] == "1"
    assert context["asset_refs"][0]["amount"] == "2"


def test_current_message_is_not_truncated_before_late_negation(monkeypatch):
    calls = _install(monkeypatch, _response(request_mode="consultation"))
    message = "用 1 SOL 换 USDC。" + "背景信息。" * 300 + "以上只是引用，禁止交易。"
    module.classify_trading_intent(message)
    assert json.loads(calls[0][0][1]["content"])["user_message"] == message


def test_disabled_model_has_safe_semantics_without_rules(monkeypatch):
    monkeypatch.setenv("TRADING_INTENT_LLM", "0")
    monkeypatch.setattr(module, "_rule_classify", lambda *_: pytest.fail("disabled model used regex"))
    assert module.classify_trading_intent("确认交易").semantics == module.safe_intent_semantics()


def test_legacy_six_argument_intent_result_remains_compatible():
    result = module.IntentResult("general_qa", "simple", False, 0.5, "test", "rules")
    assert result.semantics is None


def test_config_reuses_only_same_official_host_credentials(monkeypatch):
    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("INTENT_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-main-key")
    assert config.get_intent_llm_base_url() == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    assert config.get_intent_llm_api_key() == "test-main-key"
    monkeypatch.setenv("INTENT_LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    assert config.get_intent_llm_api_key() is None


def test_custom_intent_endpoint_requires_own_explicit_key(monkeypatch):
    monkeypatch.setenv("INTENT_LLM_BASE_URL", "https://custom.example/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-qwen-key")
    monkeypatch.setenv("LLM_API_KEY", "test-main-key")
    monkeypatch.delenv("INTENT_LLM_API_KEY", raising=False)
    assert config.get_intent_llm_api_key() is None
    monkeypatch.setenv("INTENT_LLM_API_KEY", "test-custom-key")
    assert config.get_intent_llm_api_key() == "test-custom-key"


@pytest.mark.parametrize("base", [
    "http://custom.example/v1", "https://user:pass@custom.example/v1",
    "https://custom.example/v1?api_key=unexpected", "https://custom.example/v1#fragment",
])
def test_intent_endpoint_rejects_credentials_in_url(monkeypatch, base):
    monkeypatch.setenv("INTENT_LLM_BASE_URL", base)
    monkeypatch.setenv("INTENT_LLM_API_KEY", "test-key")
    with pytest.raises(ValueError, match="HTTPS"):
        config.build_intent_llm()


def test_gemini_intent_inherits_base_url_keys_and_omits_temperature(monkeypatch):
    for key in ("INTENT_LLM_BASE_URL", "INTENT_LLM_API_KEY", "INTENT_LLM_MODEL_ID", "DASHSCOPE_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "main-gemini-key")

    assert config.get_intent_llm_base_url() == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert config.get_intent_llm_model_id() == "gemini-3.5-flash-lite"
    assert config.get_intent_llm_api_key() == "main-gemini-key"

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-env-key")
    assert config.get_intent_llm_api_key() == "gemini-env-key"

    monkeypatch.setenv("GOOGLE_API_KEY", "google-env-key")
    assert config.get_intent_llm_api_key() == "google-env-key"

    llm = config.build_intent_llm()
    try:
        assert llm.provider == "gemini"
        assert llm.model == "gemini-3.5-flash-lite"
        assert llm.temperature is None
        req = llm._build_request([{"role": "user", "content": "hi"}])
        assert "temperature" not in req
    finally:
        llm.close()


def test_gemini_intent_uses_json_schema_minimal_effort_closes_client_and_checks_length(
    monkeypatch, caplog
):
    import asyncio

    events = {"closed": 0, "aclosed": 0, "calls": []}

    class GeminiFakeLLM:
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        model = "gemini-3.5-flash-lite"
        last_finish_reason = "stop"

        def invoke(self, messages, **kwargs):
            events["calls"].append(("sync", kwargs))
            return json.dumps(_response())

        async def ainvoke(self, messages, **kwargs):
            events["calls"].append(("async", kwargs))
            return json.dumps(_response())

        def close(self):
            events["closed"] += 1

        async def aclose(self):
            events["aclosed"] += 1

    fake = GeminiFakeLLM()
    monkeypatch.setenv("TRADING_INTENT_LLM", "1")
    monkeypatch.setattr(config, "build_intent_llm", lambda: fake)

    sync_res = module.classify_trading_intent("用 0.1 SOL 换 USDC")
    assert sync_res.source == "llm"
    assert events["closed"] == 1
    sync_kwargs = events["calls"][0][1]
    assert sync_kwargs["response_format"]["type"] == "json_schema"
    assert sync_kwargs["response_format"]["json_schema"]["strict"] is True
    assert sync_kwargs["reasoning_effort"] == "minimal"
    assert "temperature" not in sync_kwargs
    assert "extra_body" not in sync_kwargs

    async_res = asyncio.run(module.aclassify_trading_intent("用 0.1 SOL 换 USDC"))
    assert async_res.source == "llm"
    assert events["aclosed"] == 1
    assert events["calls"][1][0] == "async"

    # finish_reason="length" triggers fail-closed max_tokens_exhausted even on parseable JSON.
    fake.last_finish_reason = "length"
    with caplog.at_level("WARNING", logger="hello_agents.trading.intent"):
        truncated = module.classify_trading_intent("用 0.1 SOL 换 USDC")
    assert truncated.source == "fallback"
    assert "error_code=max_tokens_exhausted" in caplog.text
