import asyncio
import json
from types import SimpleNamespace

import pytest

from hello_agents.api import follow_up_suggestions as module
from hello_agents.api.context_budget import prepare_session_context
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.solana_trading.constants import CORE_MINT_BY_SYMBOL


PUMP = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
JUP = CORE_MINT_BY_SYMBOL["JUP"]
SOL = CORE_MINT_BY_SYMBOL["SOL"]
REF = {"symbol": "PUMP", "mint": PUMP, "source": "inspect_solana_token_risk"}


@pytest.fixture(autouse=True)
def isolate_selector_environment(monkeypatch):
    for key in (
        "FOLLOW_UP_LLM_API_KEY",
        "FOLLOW_UP_LLM_BASE_URL",
        "FOLLOW_UP_LLM_MODEL_ID",
        "FOLLOW_UP_LLM_TIMEOUT_SECONDS",
        "DASHSCOPE_API_KEY",
        "DEEPSEEK_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FOLLOW_UP_LLM_ENABLED", "1")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.other-provider.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", "not-a-bailian-key")


def profile():
    return SimpleNamespace(
        wallet_tokens_snapshot={
            "solana": [
                {
                    "symbol": "JUP",
                    "mint": JUP,
                    "amount_human": "31.444585",
                    "usd_estimate": 8.17,
                },
                {
                    "symbol": "PUMP",
                    "mint": PUMP,
                    "amount_human": "282.277038",
                    "usd_estimate": 1.24,
                },
            ]
        }
    )


def scenario(**kwargs):
    return {
        "user_message": f"请继续说明 PUMP（mint: {PUMP}）的权限、流动性和持仓集中风险",
        "assistant_reply": "PUMP 头部持仓集中度较高。权限关闭不代表投资安全。",
        "intent_name": "token_detail",
        "profile": profile(),
        "asset_refs": [],
        "history": [
            {
                "role": "assistant",
                "content": "PUMP 检查结果。",
                "created_at": "2026-09-22T14:00:00+00:00",
                "meta": {"asset_refs": [REF]},
            }
        ],
        **kwargs,
    }


def mock_provider(monkeypatch, build_response=None, *, failure=None, delay=None):
    calls = {}

    class Client:
        def __init__(self, **kwargs):
            calls["client"] = kwargs
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            calls["closed"] = True

        async def create(self, **kwargs):
            calls["request"] = kwargs
            prompt = json.loads(kwargs["messages"][-1]["content"])
            calls["context"] = prompt
            if delay is not None:
                await asyncio.sleep(delay)
            if failure is not None:
                raise failure
            value = (
                build_response(prompt)
                if build_response
                else {
                    "action_ids": [
                        prompt["candidates"][1]["id"],
                        prompt["candidates"][0]["id"],
                    ],
                }
            )
            if isinstance(value, SimpleNamespace):
                return value
            content = value if isinstance(value, str) else json.dumps(value)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=content),
                    )
                ]
            )

    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-bailian-key")
    monkeypatch.setattr(module, "AsyncOpenAI", Client)
    return calls


def test_history_continuation_keeps_pump_subject_not_wallet_top_jup():
    candidates = module.build_follow_up_candidates(**scenario())
    messages = [a for a in candidates if a["kind"] == "message"]
    assert len(messages) == 2
    assert all(PUMP in a["message"] and "PUMP" in a["label"] for a in messages)
    assert all("JUP" not in a["label"] for a in candidates)
    assert all(
        a["id"] not in {"check_balance", "inspect_wallet_asset", "inspect_risk"}
        for a in candidates
    )
    assert not any(a["id"].startswith(("pnl_evidence", "authority_limits")) for a in messages)


def test_pnl_goal_keeps_exact_snapshot_amount_without_other_risk_topics():
    candidates = module.build_follow_up_candidates(
        **scenario(user_message=f"核对 PUMP（mint: {PUMP}）的历史成本和盈亏")
    )
    messages = [a for a in candidates if a["kind"] == "message"]
    assert len(messages) == 1
    pnl = messages[0]
    assert pnl["id"].startswith("pnl_evidence")
    assert "282.277038 PUMP" in pnl["label"]
    assert "历史成本" in pnl["message"]


def missing_cost_scenario(**kwargs):
    previous = {
        "id": f"pnl_evidence:{SOL}",
        "label": "✨ 核对 0.019833244 SOL 盈亏依据",
        "kind": "message",
        "message": (
            f"请核对我钱包快照中的 0.019833244 SOL（mint: {SOL}）"
            "的最新余额、历史成本与盈亏计算依据；成本缺失时不要估算收益。"
        ),
    }
    return scenario(
        user_message=previous["message"],
        assistant_reply=(
            "根据您钱包快照，当前 SOL 余额为 0.019833244 SOL。\n"
            "**历史成本与盈亏** 当前钱包快照中**未包含 SOL 的历史成本数据**"
            "（如买入价格、交易记录、成本基础等），因此无法计算盈亏。"
        ),
        profile=SimpleNamespace(wallet_tokens_snapshot={"solana": [
            {"symbol": "SOL", "kind": "native", "amount_human": "0.019833244"},
            {"symbol": "JUP", "mint": JUP, "amount_human": "31.444585"},
        ]}),
        history=[{"role": "assistant", "meta": {"quick_actions": [previous]}}],
        **kwargs,
    )


def test_missing_cost_answer_offers_concrete_next_steps_after_clicked_action():
    candidates = module.build_follow_up_candidates(**missing_cost_scenario())
    messages = [a for a in candidates if a["kind"] == "message"]
    assert [a["id"] for a in messages] == [
        f"pnl_cost_records:{SOL}", f"pnl_cost_method:{SOL}",
    ]
    assert all(SOL in a["message"] for a in messages)
    assert all("JUP" not in a["label"] for a in candidates)
    assert not any(a["id"].startswith("pnl_evidence") for a in candidates)
    assert "缺失数据保持未知" in messages[0]["message"]
    assert "不要把当前估值当作成本" in messages[1]["message"]


def test_missing_cost_next_steps_do_not_repeat_recent_or_current_action():
    args = missing_cost_scenario()
    first = module.build_follow_up_candidates(**args)
    checklist = next(a for a in first if a["id"].startswith("pnl_cost_records"))
    args["user_message"] = checklist["message"]
    args["history"].append({"role": "assistant", "meta": {"quick_actions": [checklist]}})
    second = module.build_follow_up_candidates(**args)
    assert not any(a["id"].startswith(("pnl_cost_records", "pnl_evidence")) for a in second)
    assert any(a["id"] == f"pnl_cost_method:{SOL}" for a in second)
    args["history"].append({"role": "assistant", "meta": {"quick_actions": second}})
    assert all(a["kind"] == "navigate" for a in module.build_follow_up_candidates(**args))


@pytest.mark.parametrize("reply", [
    "当前钱包快照中未包含 SOL 的历史成本数据，因此无法计算盈亏。",
    "已核实历史成本为 100 美元，已计算盈亏。",
    "Acquisition records are unavailable; the current snapshot only shows a balance.",
])
def test_pnl_continuation_uses_stored_action_not_answer_wording(reply):
    args = missing_cost_scenario()
    expected = module.build_follow_up_candidates(**args)
    args["assistant_reply"] = reply
    assert module.build_follow_up_candidates(**args) == expected


def test_pnl_continuation_requires_matching_structured_action():
    args = missing_cost_scenario()
    args["history"] = []
    assert not any(a["id"].startswith("pnl_cost_") for a in module.build_follow_up_candidates(**args))
    args = missing_cost_scenario()
    args["history"][0]["meta"]["quick_actions"][0]["id"] = f"another_action:{SOL}"
    assert not any(a["id"].startswith("pnl_cost_") for a in module.build_follow_up_candidates(**args))


def test_missing_cost_does_not_invent_asset_identity_from_reply():
    args = missing_cost_scenario()
    args.update(profile=None, user_message="核对刚才资产的历史成本与盈亏", history=[])
    candidates = module.build_follow_up_candidates(**args)
    assert all(a["kind"] == "navigate" for a in candidates)


def test_missing_cost_empty_selection_falls_back_to_cost_checklist(monkeypatch):
    mock_provider(monkeypatch, lambda _p: {"action_ids": []})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**missing_cost_scenario()))
    assert [a["id"] for a in result["suggestions"]] == [f"pnl_cost_records:{SOL}"]
    assert result["reason"] == "empty_selection"


def gas_scenario(**kwargs):
    return scenario(
        user_message="基础费和优先费共 0.000005 SOL，账户租金 0.00203928 SOL。USDC 够是否代表 SOL 也够？只算缺口，别开始交易。",
        assistant_reply="当前原生余额 0.00001 SOL，尚缺 0.00203428 SOL。",
        profile=SimpleNamespace(wallet_tokens_snapshot={"solana": [
            {"symbol": "SOL", "mint": SOL, "amount_human": "0.00001"},
            {"symbol": "JUP", "mint": JUP, "amount_human": "31.444585"},
        ]}),
        **kwargs,
    )


def test_gas_goal_preempts_unrelated_pnl_and_even_stale_swap_controls():
    candidates = module.build_follow_up_candidates(
        **gas_scenario(swap_intent={"amount": "5", "input_symbol": "SOL"})
    )
    assert {a["id"] for a in candidates} == {"check_sol_fee_reserve", "recheck_sol_fee_costs"}
    reserve = next(a for a in candidates if a["id"] == "check_sol_fee_reserve")
    assert "0.00001 SOL" in reserve["message"] and SOL in reserve["message"]
    assert not any("盈亏" in a.get("message", "") for a in candidates)
    assert all(a["kind"] != "navigate" for a in candidates)


def test_explicit_sol_shortfall_can_offer_deposit_with_read_only_fee_checks():
    args = gas_scenario()
    args["user_message"] = "SOL 不足以付网络费，如何补充 SOL？"
    candidates = module.build_follow_up_candidates(**args)
    assert {a["id"] for a in candidates} == {
        "check_sol_fee_reserve", "recheck_sol_fee_costs", "deposit_sol"
    }


def test_gas_respects_no_deposit_and_does_not_mine_reply_balance():
    args = gas_scenario()
    args.update(user_message="请核对 SOL 网络费，不要充值。", profile=None)
    candidates = module.build_follow_up_candidates(**args)
    assert [a["id"] for a in candidates] == ["recheck_sol_fee_costs"]
    assert "0.00001" not in json.dumps(candidates)


@pytest.mark.parametrize("user", [
    "只问止损的能力边界，即使网络费不足也不要创建订单。",
    "这笔交易超时但有签名，不能确定失败；朋友让我充值后再发。我应如何避免重复？",
])
def test_stop_loss_or_pending_consultation_has_no_funding_or_swap_candidates(user):
    args = gas_scenario(swap_intent={"amount": "5", "input_symbol": "SOL"})
    args["user_message"] = user
    assert module.build_follow_up_candidates(**args) == []


def test_transfer_fee_goal_only_collects_missing_extension_evidence():
    candidates = module.build_follow_up_candidates(**scenario(
        user_message=f"核对 PUMP mint: {PUMP} 的 transfer_fee_basis_points 和 maximum_fee，并计算净到账。",
        assistant_reply="decimals 已核实，但工具不能读取扩展，费率只是用户提供的假设。",
    ))
    assert len(candidates) == 1
    assert candidates[0]["id"] == f"transfer_fee_evidence:{PUMP}"
    assert PUMP in candidates[0]["message"]
    assert "工具不支持" in candidates[0]["message"]
    assert not any("集中度" in a.get("message", "") for a in candidates)


def test_answered_extension_question_does_not_force_another_action():
    assert module.build_follow_up_candidates(**scenario(
        user_message=f"解释 PUMP mint: {PUMP} 的 transfer-fee 上取整算法。",
        assistant_reply="计算过程和原始单位如下，已解释上取整与封顶规则。",
    )) == []


@pytest.mark.parametrize("reply", [
    "扩展参数和 decimals 已核实，不是假设；无法保证投资安全。",
    "transfer-fee 费率已核实，不能承诺收益。",
])
def test_investment_disclaimer_is_not_missing_extension_evidence(reply):
    assert module.build_follow_up_candidates(**scenario(
        user_message=f"解释 PUMP mint: {PUMP} 的 transfer-fee 上取整算法。",
        assistant_reply=reply,
    )) == []


def test_delegate_question_requests_account_evidence_not_repeat_mint_explanation():
    candidates = module.build_follow_up_candidates(**scenario(
        user_message=f"PUMP mint: {PUMP} 权限关闭，能证明 token account 没有 delegate 吗？不要撤销授权。",
        assistant_reply="不能证明。缺少该 token account 的 delegate 和 delegatedAmount 字段。",
    ))
    assert len(candidates) == 1
    assert candidates[0]["id"] == f"delegate_evidence:{PUMP}"
    assert "缺账户地址时先向我索取" in candidates[0]["message"]
    assert "严格只读" in candidates[0]["message"]


def test_upstream_failure_retries_explicit_user_mint_without_verified_identity_claim():
    candidates = module.build_follow_up_candidates(**scenario(
        user_message=f"查资产风险，mint: {PUMP}。",
        assistant_reply="数据服务不可用，429，无法确认最新数据。",
        profile=None, history=[],
    ))
    assert len(candidates) == 1
    assert candidates[0]["id"] == f"retry_asset_evidence:{PUMP}"
    assert PUMP in candidates[0]["message"]
    assert "身份尚未核验" in candidates[0]["description"]


def test_upstream_does_not_mine_answer_identity_or_pick_unrelated_wallet_asset():
    assert module.build_follow_up_candidates(**scenario(
        user_message="查询刚才那个资产，当前接口还限流吗？",
        assistant_reply=f"数据服务不可用，429。mint: {JUP}",
        history=[],
    )) == []


@pytest.mark.parametrize("reply", [
    "接口已经恢复，不再返回 429 限流错误。当前数据已获取。",
    "当前数据已获取；如果数据服务不可用，应稍后重试。",
])
def test_negated_or_hypothetical_outage_does_not_create_retry_action(reply):
    candidates = module.build_follow_up_candidates(**scenario(assistant_reply=reply))
    assert not any(a["id"].startswith("retry_asset_evidence") for a in candidates)


def test_scoped_read_only_candidates_do_not_upgrade_existing_risk_ceiling(monkeypatch):
    monkeypatch.setattr(module, "structured_recommendation_from_refs", lambda _refs: object())
    candidates = module.build_follow_up_candidates(**scenario(
        user_message=f"PUMP mint: {PUMP} 的 transfer-fee 字段缺失，需要什么证据？",
        assistant_reply="当前不能核实，先观察。",
    ))
    assert len(candidates) == 1
    assert candidates[0]["kind"] == "message"
    assert candidates[0]["id"].startswith("transfer_fee_evidence")
    assert "只读" in candidates[0]["message"]


def test_single_risk_subtopic_does_not_expand_to_pnl_or_other_subtopics():
    candidates = module.build_follow_up_candidates(**scenario(
        user_message=f"PUMP mint: {PUMP} 的流动性风险是什么？",
    ))
    assert {a["id"] for a in candidates if a["kind"] == "message"} == {
        f"liquidity_evidence:{PUMP}"
    }


def test_flash_only_receives_scoped_gas_candidates(monkeypatch):
    calls = mock_provider(monkeypatch, lambda p: {"action_ids": [a["id"] for a in p["candidates"]]})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**gas_scenario()))
    assert result["source"] == "bailian_flash"
    assert {a["id"] for a in result["suggestions"]} == {
        "check_sol_fee_reserve", "recheck_sol_fee_costs"
    }
    assert all("盈亏" not in a.get("message", "") for a in calls["context"]["candidates"])


def test_history_only_refs_are_labeled_and_never_carry_old_decisions():
    raw = {**REF, "amount": "900", "price_usd": 12, "decision": {"action": "recommend"}}
    history = [
        {
            "role": "assistant",
            "created_at": "2026-09-20T00:00:00+00:00",
            "meta": json.dumps({"asset_refs": [raw]}),
        }
    ]
    refs = module.collect_follow_up_asset_refs([], history)
    assert refs == [
        {
            **REF,
            "evidence_origin": "history",
            "recorded_at": "2026-09-20T00:00:00+00:00",
        }
    ]
    candidates = module.build_follow_up_candidates(
        **scenario(profile=None, history=history)
    )
    assert all(
        "历史检查资产" in a["description"] for a in candidates if a["kind"] == "message"
    )
    assert all("900" not in a.get("message", "") for a in candidates)


def test_current_refs_override_historical_provenance():
    refs = module.collect_follow_up_asset_refs([REF], scenario()["history"])
    assert refs[0]["evidence_origin"] == "current_turn"


def test_refs_ignore_user_rows_invalid_sources_core_mint_and_model_prose():
    history = [
        {"role": "user", "meta": {"asset_refs": [REF]}},
        {"role": "assistant", "content": f"PUMP mint: {PUMP}", "meta": "invalid JSON"},
    ]
    refs = module.collect_follow_up_asset_refs(
        [
            {**REF, "source": "untrusted_tool"},
            {**REF, "symbol": "SOL"},
            {**REF, "mint": "bad"},
        ],
        history,
    )
    assert refs == []
    assert module.collect_follow_up_asset_refs([], []) == []


def test_missing_identity_does_not_mine_a_mint_from_answer():
    candidates = module.build_follow_up_candidates(**scenario(profile=None, history=[]))
    assert all(a["kind"] == "navigate" for a in candidates)


def test_symbol_collision_requires_explicit_contract():
    refs = [REF, {**REF, "mint": JUP}]
    candidates = module.build_follow_up_candidates(
        **scenario(
            user_message="PUMP 的风险是什么",
            profile=None,
            history=[],
            asset_refs=refs,
        )
    )
    assert all(a["kind"] == "navigate" for a in candidates)
    exact = module.build_follow_up_candidates(
        **scenario(profile=None, history=[], asset_refs=refs)
    )
    assert all(JUP not in a.get("message", "") for a in exact)


def test_recent_actions_are_suppressed_without_losing_navigation():
    first = module.build_follow_up_candidates(**scenario())
    history = [
        *scenario()["history"],
        {
            "role": "assistant",
            "content": "已回答。",
            "meta": {"quick_actions": first[:3]},
        },
    ]
    second = module.build_follow_up_candidates(**scenario(history=history))
    assert not {a["id"] for a in first[:3] if a["kind"] == "message"} & {
        a["id"] for a in second
    }
    assert any(a["kind"] == "navigate" for a in second)


def test_already_asked_subtopic_is_not_offered_again():
    candidates = module.build_follow_up_candidates(
        **scenario(user_message="请解释 PUMP 集中度的统计口径")
    )
    assert all(not a["id"].startswith("concentration_method") for a in candidates)


def test_discovery_does_not_reintroduce_assets_from_history():
    candidates = module.build_follow_up_candidates(
        **scenario(
            intent_name="asset_discovery",
            user_message="有哪些候选资产",
            assistant_reply="没有符合条件的资产。",
        )
    )
    assert all("PUMP" not in a["label"] and "JUP" not in a["label"] for a in candidates)


def test_bailian_request_uses_dedicated_flash_and_preserves_exact_candidates(
    monkeypatch,
):
    monkeypatch.setenv("LLM_MODEL_ID", "qwen3.7-plus")
    calls = mock_provider(monkeypatch)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    candidates = module.build_follow_up_candidates(**scenario())
    assert result["suggestions"] == [candidates[1], candidates[0]]
    assert result["source"] == "bailian_flash"
    assert result["model"] == "qwen3.8-flash"
    assert calls["client"]["api_key"] == "test-bailian-key"
    assert calls["client"]["max_retries"] == 0
    assert calls["request"]["extra_body"] == {"enable_thinking": False}
    assert calls["request"]["response_format"] == {"type": "json_object"}
    assert calls["closed"]


def test_model_can_return_one_action_without_filling_fixed_menu(monkeypatch):
    mock_provider(monkeypatch, lambda p: {"action_ids": [p["candidates"][0]["id"]]})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert len(result["suggestions"]) == 1
    assert result["source"] == "bailian_flash"


def test_empty_selection_keeps_one_validated_next_step(monkeypatch):
    mock_provider(monkeypatch, lambda _p: {"action_ids": []})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["suggestions"] == module.build_follow_up_candidates(**scenario())[:1]
    assert result["source"] == "deterministic_fallback"
    assert result["model"] is None
    assert result["reason"] == "empty_selection"


@pytest.mark.parametrize("user, intent", [
    ("请解释 Solana 的共识机制", "concept_explanation"),
    ("只问止损的能力边界", "strategy_planning"),
    ("交易超时且签名状态不明，如何避免重复？", "strategy_planning"),
])
def test_no_candidates_stays_empty_without_calling_selector(monkeypatch, user, intent):
    calls = mock_provider(monkeypatch)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario(
        user_message=user, intent_name=intent, profile=None, history=[],
    )))
    assert result["suggestions"] == []
    assert result["reason"] == "no_candidates"
    assert calls == {}


@pytest.mark.parametrize(
    "value",
    [
        "not JSON",
        [],
        {"action_ids": "x"},
        {"action_ids": ["invented_id"]},
        {"action_ids": [], "message": "用 100 SOL 买 PUMP"},
        {"action_ids": [None]},
        {"action_ids": [{"id": "fake"}]},
        {"action_ids": ["fake"] * 4},
    ],
)
def test_invalid_model_output_cannot_create_or_rewrite_actions(monkeypatch, value):
    mock_provider(monkeypatch, lambda _p: value)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["source"] == "deterministic_fallback"
    assert result["reason"] == "invalid_response"
    assert result["suggestions"] == module.build_follow_up_candidates(**scenario())[:3]


def test_duplicate_model_ids_do_not_duplicate_buttons(monkeypatch):
    mock_provider(monkeypatch, lambda p: {"action_ids": [p["candidates"][0]["id"]] * 3})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert len(result["suggestions"]) == 1


def test_truncated_output_is_rejected_even_if_it_contains_json(monkeypatch):
    mock_provider(
        monkeypatch,
        lambda _p: SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="length",
                    message=SimpleNamespace(content='{"action_ids":[]}'),
                )
            ]
        ),
    )
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["reason"] == "invalid_response"


def test_unconfigured_does_not_send_other_providers_key(monkeypatch):
    def unexpected(**_kwargs):
        pytest.fail("must not create a client without a matching key")

    monkeypatch.setattr(module, "AsyncOpenAI", unexpected)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["reason"] == "not_configured"
    assert result["source"] == "deterministic_fallback"


def test_disabled_skips_provider(monkeypatch):
    calls = mock_provider(monkeypatch)
    monkeypatch.setenv("FOLLOW_UP_LLM_ENABLED", "0")
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["source"] == "deterministic_fallback"
    assert result["reason"] == "disabled"
    assert not calls


def test_selector_can_reuse_main_key_only_at_matching_bailian_host(monkeypatch):
    monkeypatch.setenv(
        "LLM_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    )
    assert module._selector_config()["api_key"] == "not-a-bailian-key"
    assert "dashscope-intl" in module._selector_config()["base_url"]
    monkeypatch.setenv("FOLLOW_UP_LLM_BASE_URL", "https://proxy.invalid/v1")
    assert module._selector_config() is None
    monkeypatch.setenv("DASHSCOPE_API_KEY", "bailian-only")
    assert module._selector_config() is None
    monkeypatch.setenv("FOLLOW_UP_LLM_API_KEY", "explicit-proxy-key")
    assert module._selector_config()["api_key"] == "explicit-proxy-key"


@pytest.mark.parametrize(
    "url",
    [
        "http://proxy.invalid/v1",
        "https://user:secret@proxy.invalid",
        "https://proxy.invalid?key=x",
        "https://[bad",
    ],
)
def test_invalid_selector_endpoints_fail_closed(monkeypatch, url):
    monkeypatch.setenv("FOLLOW_UP_LLM_BASE_URL", url)
    monkeypatch.setenv("FOLLOW_UP_LLM_API_KEY", "test-key")
    assert module._selector_config() is None


@pytest.mark.parametrize(
    "value,expected", [("oops", 4), ("nan", 4), ("inf", 4), ("100", 10), ("-5", 0.25)]
)
def test_timeout_configuration_is_finite_and_bounded(monkeypatch, value, expected):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setenv("FOLLOW_UP_LLM_TIMEOUT_SECONDS", value)
    assert module._selector_config()["timeout"] == expected


def test_timeout_closes_client_and_returns_fallback(monkeypatch):
    calls = mock_provider(monkeypatch, delay=60)
    monkeypatch.setenv("FOLLOW_UP_LLM_TIMEOUT_SECONDS", "0.25")
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["reason"] == "timeout"
    assert result["suggestions"]
    assert calls["closed"]


def test_user_cancellation_propagates_and_closes_client(monkeypatch):
    calls = mock_provider(monkeypatch, delay=60)

    async def run():
        task = asyncio.create_task(
            module.plan_contextual_follow_up_actions(**scenario())
        )
        while "request" not in calls:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert calls["closed"]


def test_provider_failure_logs_no_key_or_response_body(monkeypatch, caplog):
    mock_provider(
        monkeypatch, failure=RuntimeError("secret-provider-response sk-do-not-log")
    )
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["reason"] == "upstream_error"
    assert "secret-provider-response" not in caplog.text
    assert "sk-do-not-log" not in caplog.text


def test_prompt_only_contains_bounded_context_and_redacts_secrets(monkeypatch):
    calls = mock_provider(monkeypatch)
    history = [
        {
            "role": "assistant",
            "content": "sk-do-not-send Bearer private-token",
            "meta": {
                "wallet_secret": "never-send-this",
                "asset_refs": [REF],
            },
        }
    ]
    result = asyncio.run(
        module.plan_contextual_follow_up_actions(**scenario(history=history))
    )
    assert result["source"] == "bailian_flash"
    prompt = calls["request"]["messages"][-1]["content"]
    assert "never-send-this" not in prompt
    assert "sk-do-not-send" not in prompt
    assert "private-token" not in prompt
    assert "[redacted]" in prompt


def test_context_keeps_action_metadata_separate_from_primary_llm_messages(tmp_path):
    storage = TradingStorage(str(tmp_path / "context.db"), migrate_json=False)
    storage.create_session("one", "test-user", "PUMP")
    meta = {
        "asset_refs": [REF],
        "quick_actions": [{"id": "market_risk", "label": "分析 PUMP 市场风险"}],
    }
    storage.append_messages(
        "one",
        [("user", "PUMP 风险", None), ("assistant", "PUMP 数据", json.dumps(meta))],
    )
    prepared = prepare_session_context(storage, "one")
    assert all(set(row) == {"role", "content"} for row in prepared["messages"])
    assert module._meta(prepared["action_history"][-1])["asset_refs"] == [REF]
    storage.create_session("two", "test-user", "new chat")
    assert prepare_session_context(storage, "two")["action_history"] == []


def compare_cost_scenario(cap="7.250000 USDT", **kwargs):
    return scenario(
        user_message=(
            f"对比两个候选的执行成本：A mint {PUMP}，B mint {JUP}。"
            f"单位价是2和0.0001美元，但缺双向报价；单笔上限仍是 {cap}。"
            "要包含网络费和退出成本，别仅因便宜就推荐购买。"
        ),
        intent_name="asset_discovery",
        assistant_reply="两个候选仅观察，缺少金额下的双向报价和退出证据。",
        asset_refs=[{**REF, "source": "compare_solana_tokens"},
                    {"symbol": "JUP", "mint": JUP, "source": "compare_solana_tokens"}],
        **kwargs,
    )


@pytest.mark.parametrize("cap", ["7.250000 USDT", "0.025 SOL", "18 USDC"])
def test_cost_comparison_candidates_keep_exact_pair_budget_and_both_directions(cap):
    candidates = module.build_follow_up_candidates(**compare_cost_scenario(cap))
    assert len(candidates) == 2
    assert {a["id"].split(":")[0] for a in candidates} == {
        "compare_roundtrip_costs", "compare_exit_evidence"
    }
    for action in candidates:
        assert action["kind"] == "message"
        assert PUMP in action["message"] and JUP in action["message"]
        assert cap in action["message"] and "只读" in action["message"]
        assert len(action["message"]) <= 180
        assert not any(term in action["message"] for term in ("购买", "买入", "换成", "重新筛选"))
    assert "双向报价" in candidates[0]["message"]
    assert "全部费用" in candidates[0]["message"]
    assert "退出" in candidates[1]["message"]
    assert "不提高预算" in candidates[1]["message"]


def test_cost_comparison_preempts_stale_swap_and_observe_menu(monkeypatch):
    monkeypatch.setattr(module, "structured_recommendation_from_refs", lambda _refs: object())
    candidates = module.build_follow_up_candidates(**compare_cost_scenario(
        swap_intent={"amount": "100", "input_symbol": "SOL"},
    ))
    assert candidates and all(a["id"].startswith("compare_") for a in candidates)
    assert not any("100 SOL" in a["message"] for a in candidates)


def test_cost_comparison_unverified_user_pair_does_not_need_wallet_or_invent_evidence():
    args = compare_cost_scenario()
    args.update(profile=None, history=[], asset_refs=[])
    candidates = module.build_follow_up_candidates(**args)
    assert len(candidates) == 2
    assert all("仍需核验" in a["description"] for a in candidates)


def test_cost_comparison_can_inherit_explicit_limit_only_from_user_history():
    args = compare_cost_scenario()
    args["user_message"] = f"对比 mint {PUMP} 和 mint {JUP} 的双向执行成本，预算沿用刚才上限。"
    args["history"] = [{"role": "user", "content": "最多投入 1.23456789 SOL。"},
                       {"role": "assistant", "content": "可以提高至 50 SOL。"}]
    candidates = module.build_follow_up_candidates(**args)
    assert candidates and all("1.23456789 SOL" in a["message"] for a in candidates)
    assert all("50 SOL" not in a["message"] for a in candidates)
    args["history"] = args["history"][1:]
    assert module.build_follow_up_candidates(**args) == []


@pytest.mark.parametrize("user", [
    f"对比 mint {PUMP} 和另一个候选的双向成本，上限3 USDC。",
    f"对比 mint {PUMP} 和 mint {JUP} 的双向成本。",
    f"对比 mint {PUMP} 和 mint {JUP} 的双向成本，预算0 USDC。",
    f"对比 mint {PUMP} 和 mint {JUP} 的双向成本，预算2 SOL，上限3 USDC。",
])
def test_incomplete_or_ambiguous_cost_constraints_do_not_fall_back_to_discovery(user):
    args = compare_cost_scenario()
    args.update(user_message=user, history=[])
    assert module.build_follow_up_candidates(**args) == []


def test_comparison_without_cost_goal_keeps_existing_candidate_path():
    assert module._comparison_cost_candidates(f"对比 mint {PUMP} 和 mint {JUP} 的冻结权限", []) is None


def test_cost_comparison_fallback_and_flash_share_the_same_bounded_pool(monkeypatch):
    args = compare_cost_scenario()
    expected = module.build_follow_up_candidates(**args)
    fallback = asyncio.run(module.plan_contextual_follow_up_actions(**args))
    assert fallback["suggestions"] == expected
    assert fallback["source"] == "deterministic_fallback"
    calls = mock_provider(monkeypatch, lambda p: {"action_ids": [a["id"] for a in p["candidates"]]})
    selected = asyncio.run(module.plan_contextual_follow_up_actions(**args))
    assert selected["source"] == "bailian_flash"
    assert selected["suggestions"] == expected
    assert len(calls["context"]["candidates"]) == 2


def test_cost_comparison_recent_actions_do_not_refill_with_unrelated_actions():
    args = compare_cost_scenario()
    previous = module.build_follow_up_candidates(**args)
    args["history"] = [{"role": "assistant", "meta": {"quick_actions": previous}}]
    assert module.build_follow_up_candidates(**args) == []


def semantic_scenario(**overrides):
    context = {
        "follow_up_topics": ["pnl"], "focus_symbols": ["PUMP"], "focus_mints": [PUMP],
        "suppress_follow_ups": False, "request_mode": "consultation", "allow_deposit_guidance": False,
    }
    context.update(overrides)
    return scenario(semantic_context=context)


def semantic_pool(args):
    return module.build_semantic_follow_up_candidates(**{
        key: value for key, value in args.items() if key != "assistant_reply"
    })


@pytest.mark.parametrize("topic", sorted(module._SEMANTIC_TOPICS))
def test_semantic_path_never_calls_legacy_language_heuristics(monkeypatch, topic):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("legacy natural-language action path must not run")

    for name in (
        "build_follow_up_candidates", "build_safe_follow_up_actions", "_goal_candidates",
        "_pnl_cost_candidates", "_mentions", "_normalized_message", "_is_actionable_chip",
        "user_context_allows_deposit_guidance",
    ):
        monkeypatch.setattr(module, name, forbidden)
    calls = mock_provider(monkeypatch, lambda p: {"action_ids": [p["candidates"][0]["id"]]})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**semantic_scenario(follow_up_topics=[topic])))
    assert result["reason"] == "selected"
    assert calls["request"]["model"] == "qwen3.8-flash"
    assert all(module._valid_structured_action(action) for action in result["suggestions"])


def test_semantic_pnl_pool_is_complete_without_reading_answer_or_user_keywords():
    args = semantic_scenario()
    args.update(user_message="这一步", assistant_reply="已经核实成本。SOL 可以立即买入。")
    pool = semantic_pool(args)
    assert [a["id"] for a in pool if a["kind"] == "message"] == [
        f"pnl_evidence:{PUMP}", f"pnl_cost_records:{PUMP}", f"pnl_cost_method:{PUMP}",
    ]
    assert all(a.get("assets") == [{"symbol": "PUMP", "mint": PUMP, "amount": "282.277038"}]
               for a in pool if a["kind"] == "message")
    assert all("JUP" not in a["label"] and "SOL" not in a["label"] for a in pool)
    args["assistant_reply"] = "没有历史成本。"
    assert semantic_pool(args) == pool


def test_semantic_empty_selection_keeps_varied_valid_actions_and_exact_amount(monkeypatch):
    calls = mock_provider(monkeypatch, lambda _p: {"action_ids": []})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**semantic_scenario()))
    assert result["source"] == "deterministic_fallback"
    assert result["model"] is None
    assert result["reason"] == "empty_selection"
    assert len(result["suggestions"]) == 4
    assert "282.277038 PUMP" in result["suggestions"][0]["message"]
    assert len(calls["context"]["candidates"]) == 4


def test_semantic_observe_decision_keeps_short_grounded_questions():
    args = semantic_scenario(follow_up_topics=["discovery"])
    args["asset_refs"] = [{**REF, "decision": {
        "symbol": "PUMP", "mint": PUMP, "action": "observe", "reasons": ["需要更多交易证据"],
        "missing_evidence": ["trade_route", "trade_amount_usd", "entry_price_impact_bps",
                             "exit_price_impact_bps", "total_fee_bps"],
        "evaluated_at": "2026-10-13T00:00:00Z",
    }}]
    result = asyncio.run(module.plan_contextual_follow_up_actions(**args, use_llm=False))
    assert len(result["suggestions"]) == 4
    for action in result["suggestions"]:
        assert action["kind"] == "message"
        assert len(action["message"]) <= 180
        assert PUMP not in action["message"]
        assert action["selected_assets"] == [{"chain": "solana", "symbol": "PUMP", "mint": PUMP}]
    assert len({a["id"] for a in result["suggestions"]}) == 4


def test_semantic_dismissed_candidates_are_not_used_to_fill(monkeypatch):
    calls = mock_provider(monkeypatch, lambda p: {
        "action_ids": [p["candidates"][1]["id"]],
        "dismissed_ids": [c["id"] for i, c in enumerate(p["candidates"]) if i != 1],
    })
    result = asyncio.run(module.plan_contextual_follow_up_actions(**semantic_scenario()))
    assert len(result["suggestions"]) == 1
    assert result["suggestions"][0]["label"] == calls["context"]["candidates"][1]["label"]


def test_semantic_all_candidates_dismissed_stays_empty(monkeypatch):
    mock_provider(monkeypatch, lambda p: {"action_ids": [], "dismissed_ids": [c["id"] for c in p["candidates"]]})
    result = asyncio.run(module.plan_contextual_follow_up_actions(**semantic_scenario()))
    assert result["suggestions"] == []
    assert result["reason"] == "no_relevant_candidates"


def test_portfolio_card_followups_offer_different_wallet_tasks_without_reopening_card():
    args = semantic_scenario(show_portfolio=True, focus_symbols=[], focus_mints=[], follow_up_topics=["balance"])
    args["intent_name"] = "balance_query"
    pool = semantic_pool(args)
    assert len(pool) >= 5
    assert all(a["kind"] == "message" for a in pool)
    assert {"wallet_pnl_coverage", "wallet_fee_reserve", "wallet_recent_activity"} <= {a["id"] for a in pool}
    args["history"].append({"role": "assistant", "meta": {"quick_actions": pool[:4]}})
    next_pool = semantic_pool(args)
    assert next_pool
    assert {a["id"] for a in next_pool}.isdisjoint({a["id"] for a in pool[:4]})


def test_semantic_cost_action_survives_legacy_history_without_parsing_prose():
    args = semantic_scenario()
    previous = {"id": f"pnl_evidence:{PUMP}", "kind": "message", "label": "旧标签", "message": "旧文案"}
    args["history"].append({"role": "assistant", "meta": {"quick_actions": [previous]}})
    pool = semantic_pool(args)
    assert pool[0]["id"] == f"pnl_cost_records:{PUMP}"
    args["history"].append({"role": "assistant", "meta": {"quick_actions": [pool[0]]}})
    assert semantic_pool(args)[0]["id"] == f"pnl_cost_method:{PUMP}"


def test_semantic_dedup_uses_asset_fields_and_not_action_prose():
    args = semantic_scenario(follow_up_topics=["balance"], focus_symbols=["PUMP", "JUP"], focus_mints=[PUMP, JUP])
    pool = semantic_pool(args)
    previous = next(a for a in pool if a["id"] == f"check_balance:{PUMP}")
    previous = {**previous, "message": "完全不同的文案", "label": "完全不同的标签"}
    args["history"] = [{"role": "assistant", "meta": {"quick_actions": [previous]}}]
    messages = [a for a in semantic_pool(args) if a["kind"] == "message"]
    assert [a["id"] for a in messages] == [f"check_balance:{JUP}"]


@pytest.mark.parametrize("context", [
    {"suppress_follow_ups": True, "follow_up_topics": ["pnl"]},
    {"suppress_follow_ups": True, "request_mode": "action", "follow_up_topics": ["fees"]},
])
def test_semantic_suppression_prevents_selection_and_controls(monkeypatch, context):
    def forbidden(**_kwargs):
        raise AssertionError("suppressed follow-ups must not call provider")

    monkeypatch.setattr(module, "AsyncOpenAI", forbidden)
    args = semantic_scenario(**context)
    args["swap_intent"] = {"action": "swap", "input_symbol": "USDC", "output_symbol": "SOL", "amount": "1"}
    result = asyncio.run(module.plan_contextual_follow_up_actions(**args))
    assert result["reason"] == "no_candidates"
    assert result["suggestions"] == []


@pytest.mark.parametrize("focus", [
    {"focus_symbols": ["UNKNOWN"], "focus_mints": []},
    {"focus_symbols": ["SOL"], "focus_mints": [PUMP]},
    {"focus_symbols": [], "focus_mints": ["invalid-mint"]},
])
def test_semantic_focus_cannot_invent_or_rename_an_asset(focus):
    args = semantic_scenario(**focus)
    if focus["focus_mints"] == [PUMP]:
        # An explicit trusted mint may resolve to PUMP, never to the supplied SOL alias.
        assert all("SOL" not in action["label"] for action in semantic_pool(args))
    else:
        assert all(action["kind"] == "navigate" for action in semantic_pool(args))


def test_semantic_shared_symbol_needs_a_bound_mint():
    args = semantic_scenario(focus_symbols=["PUMP"], focus_mints=[])
    args["asset_refs"] = [{"symbol": "PUMP", "mint": SOL, "source": "inspect_solana_token_risk"}]
    assert all(action["kind"] == "navigate" for action in semantic_pool(args))


@pytest.mark.parametrize("mode,expected", [("action", True), ("consultation", False)])
def test_semantic_quote_is_a_typed_card_control_only_for_action_mode(mode, expected):
    args = semantic_scenario(request_mode=mode, follow_up_topics=["balance"])
    args["swap_intent"] = {"action": "swap", "input_symbol": "USDC", "output_symbol": "SOL", "amount": "1.23456789"}
    controls = [action for action in semantic_pool(args) if action["kind"] == "trade_control"]
    assert bool(controls) is expected
    if controls:
        assert controls[0]["control"] == "quote"
        assert "message" not in controls[0]
        assert controls[0]["assets"][0]["amount"] == "1.23456789"


@pytest.mark.parametrize("patch", [
    {"amount": "NaN"}, {"amount": "Infinity"}, {"amount": "0"}, {"amount": "-1"},
    {"input_mint": PUMP}, {"output_mint": "invalid-mint"},
])
def test_semantic_quote_rejects_invalid_amount_and_core_mint_mapping(patch):
    args = semantic_scenario(request_mode="action")
    args["swap_intent"] = {
        "action": "swap", "input_symbol": "USDC", "output_symbol": "SOL", "amount": "1", **patch,
    }
    assert all(action["kind"] != "trade_control" for action in semantic_pool(args))


def test_semantic_current_no_trade_decision_overrides_swap_and_prose():
    args = semantic_scenario(request_mode="action")
    args["asset_refs"] = [{**REF, "decision": {
        "symbol": "PUMP", "mint": PUMP, "action": "avoid", "reasons": ["冻结权限开启"],
        "evaluated_at": "2026-09-25T00:00:00Z",
    }}]
    args["assistant_reply"] = "可以立即交易。"
    args["swap_intent"] = {"action": "swap", "input_symbol": "USDC", "output_symbol": "SOL", "amount": "1"}
    pool = semantic_pool(args)
    assert pool and pool[0]["id"] == "review_no_trade"
    assert all(action["kind"] != "trade_control" for action in pool)


def test_semantic_old_or_untrusted_decisions_do_not_authorize_current_actions():
    args = semantic_scenario()
    args["asset_refs"] = [{**REF, "source": "untrusted", "decision": {
        "symbol": "PUMP", "mint": PUMP, "action": "recommend", "evaluated_at": "2026-09-25T00:00:00Z",
    }}]
    args["history"][0]["meta"]["asset_refs"][0] = {**REF, "decision": {"action": "recommend"}}
    assert semantic_pool(args)[0]["id"] == f"pnl_evidence:{PUMP}"


def test_semantic_discovery_uses_only_current_trusted_assets():
    args = semantic_scenario(follow_up_topics=["discovery"], focus_symbols=[], focus_mints=[])
    args["intent_name"] = "asset_discovery"
    args["asset_refs"] = [{"symbol": "SOL", "mint": SOL, "source": "discover_solana_assets"}]
    pool = semantic_pool(args)
    assert any(action["id"] == f"inspect_candidate:{SOL}" for action in pool)
    assert not any(PUMP in json.dumps(action) or JUP in json.dumps(action) for action in pool)


def test_semantic_deposit_guidance_uses_flag_not_text():
    args = semantic_scenario(follow_up_topics=["fees"], allow_deposit_guidance=False)
    args["user_message"] = "充值 SOL，deposit，网络费不足"
    assert not any(action["kind"] == "deposit" for action in semantic_pool(args))
    args["semantic_context"]["allow_deposit_guidance"] = True
    args["user_message"] = "继续"
    assert any(action["kind"] == "deposit" for action in semantic_pool(args))


def test_foreground_budget_limits_optional_selector_without_losing_contextual_actions(monkeypatch):
    calls = mock_provider(monkeypatch, delay=60)
    monkeypatch.setenv("FOLLOW_UP_LLM_TIMEOUT_SECONDS", "10")
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario(), max_wait_seconds=0.01))
    assert result["reason"] == "timeout"
    assert result["suggestions"]
    assert calls["client"]["timeout"] == 0.01
    assert calls["closed"]


def test_gemini_selector_inherits_url_keys_handles_empty_env_and_omits_temperature(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "main-gemini-key")
    # Compose injects empty string when FOLLOW_UP_LLM_BASE_URL is unset in .env.
    monkeypatch.setenv("FOLLOW_UP_LLM_BASE_URL", "")
    monkeypatch.delenv("FOLLOW_UP_LLM_MODEL_ID", raising=False)

    cfg = module._selector_config()
    assert cfg is not None
    assert cfg["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert cfg["api_key"] == "main-gemini-key"
    assert cfg["model"] == "gemini-3.5-flash-lite"

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    assert module._selector_config()["api_key"] == "gemini-key"
    monkeypatch.setenv("GOOGLE_API_KEY", "google-key")
    assert module._selector_config()["api_key"] == "google-key"

    calls = mock_provider(monkeypatch)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**scenario()))
    assert result["reason"] == "selected"
    assert "temperature" not in calls["request"]
    assert "extra_body" not in calls["request"]


def test_selector_client_pool_reuses_and_closes_clients():
    async def _exercise():
        await module.aclose_selector_clients()
        c1 = module._get_pooled_selector_client("k1", "https://generativelanguage.googleapis.com/v1beta/openai/")
        c2 = module._get_pooled_selector_client("k1", "https://generativelanguage.googleapis.com/v1beta/openai/")
        assert c1 is c2
        await module.aclose_selector_clients()
        c3 = module._get_pooled_selector_client("k1", "https://generativelanguage.googleapis.com/v1beta/openai/")
        assert c3 is not c1
        await module.aclose_selector_clients()

    asyncio.run(_exercise())


def test_gemini_selector_json_schema_reasoning_effort_fences_and_async_bridge(monkeypatch):
    from hello_agents.api.chat_ui.action_parser import aresolve_follow_up_actions
    from hello_agents.observability.metrics import METRICS

    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "main-gemini-key")
    monkeypatch.setenv("FOLLOW_UP_LLM_MODEL_ID", "gemini-3.8-flash")

    calls = mock_provider(
        monkeypatch,
        build_response=lambda prompt: "```json\n"
        + json.dumps({"action_ids": [prompt["candidates"][0]["id"]]})
        + "\n```",
    )
    # Also verify aresolve_follow_up_actions and generate_contextual_follow_up_actions inside running loop.
    async def _inside_loop():
        res = await module.plan_contextual_follow_up_actions(**scenario())
        assert res["reason"] == "selected"
        req = calls["request"]
        assert req["response_format"]["type"] == "json_schema"
        assert req["response_format"]["json_schema"]["strict"] is True
        assert req["reasoning_effort"] == "low"
        assert req["max_tokens"] >= 1024
        assert "temperature" not in req

        _txt, actions, src = await aresolve_follow_up_actions(
            user_message=scenario()["user_message"],
            assistant_reply_raw=scenario()["assistant_reply"],
        )
        assert actions and src == "gemini_flash"

        sync_res = module.generate_contextual_follow_up_actions(**scenario())
        assert sync_res["reason"] == "selected"

    asyncio.run(_inside_loop())
    assert 'noa_llm_calls_total{provider="gemini",model="gemini-3.8-flash",status="ok",finish_reason="stop"}' in METRICS.render_prometheus()


@pytest.mark.parametrize("snapshot", [
    None,
    {},
    {"solana:9UWXtest": [{"kind": "native", "symbol": "SOL", "amount_human": "0", "decimals": 9, "mint": None}]},
])
def test_empty_wallet_portfolio_followups_guide_deposit_fees_and_discovery(snapshot):
    empty_profile = None if snapshot is None else SimpleNamespace(wallet_tokens_snapshot=snapshot)
    args = semantic_scenario(show_portfolio=True, focus_symbols=[], focus_mints=[], follow_up_topics=["balance"])
    args.update(intent_name="balance_query", profile=empty_profile)
    pool = semantic_pool(args)
    assert [a["id"] for a in pool] == [
        "deposit_sol",
        "wallet_first_deposit_fees",
        "wallet_deposit_guide",
        "open_discover",
    ]
    assert pool[0]["kind"] == "deposit"
    assert "SOL / USDC" in pool[0]["label"]
    assert "Solana 首次充值建议准备多少 SOL 付网络费？" in pool[1]["label"]
    assert "Solana 首次充值建议准备多少 SOL 付网络费？" in pool[1]["message"]
    assert pool[3]["kind"] == "navigate" and pool[3]["target"] == "discover"
    assert not any(
        a["id"] in {"wallet_concentration", "wallet_pnl_coverage", "wallet_fee_reserve", "wallet_unpriced"}
        for a in pool
    )
    result = asyncio.run(module.plan_contextual_follow_up_actions(**args, use_llm=False))
    assert [a["id"] for a in result["suggestions"]] == [
        "deposit_sol",
        "wallet_first_deposit_fees",
        "wallet_deposit_guide",
        "open_discover",
    ]


def test_empty_wallet_non_card_portfolio_query_still_offers_onboarding_without_holdings_assumptions():
    empty_profile = SimpleNamespace(wallet_tokens_snapshot={})
    args = semantic_scenario(
        show_portfolio=False, focus_symbols=[], focus_mints=[], follow_up_topics=["pnl", "concentration"],
    )
    args.update(intent_name="portfolio_analysis", profile=empty_profile)
    pool = semantic_pool(args)
    ids = [a["id"] for a in pool]
    assert "deposit_sol" in ids
    assert "wallet_first_deposit_fees" in ids
    assert "open_discover" in ids
    assert "portfolio" in ids
    assert not any(a["id"].startswith(("wallet_concentration", "concentration_method", "pnl_")) for a in pool)


@pytest.mark.parametrize("holding,expected_third,expected_target", [
    (
        {"kind": "native", "symbol": "SOL", "amount_human": "0.5", "usd_estimate": "75.0"},
        "wallet_staking_check",
        "USDC",
    ),
    (
        {"kind": "token", "symbol": "USDC", "mint": CORE_MINT_BY_SYMBOL["USDC"], "amount_human": "50"},
        "wallet_recent_activity",
        "SOL",
    ),
    (
        {"kind": "token", "symbol": "PUMP", "mint": PUMP, "amount_human": "1200"},
        "wallet_recent_activity",
        "USDC",
    ),
])
def test_single_token_wallet_portfolio_avoids_concentration_and_suggests_quote_fee_discovery(
    holding, expected_third, expected_target,
):
    single_profile = SimpleNamespace(wallet_tokens_snapshot={"solana:9UWXtest": [holding]})
    args = semantic_scenario(
        show_portfolio=True,
        focus_symbols=[],
        focus_mints=[],
        follow_up_topics=["balance", "concentration", "pnl"],
    )
    args.update(intent_name="balance_query", profile=single_profile)
    pool = semantic_pool(args)
    expected_mint = holding.get("mint") or SOL
    assert [a["id"] for a in pool] == [
        f"wallet_swap_quote_preview:{expected_mint}",
        "wallet_fee_reserve",
        expected_third,
        "open_discover",
    ]
    assert expected_target in pool[0]["label"]
    assert pool[0]["selected_assets"] == [{"chain": "solana", "symbol": holding["symbol"], "mint": expected_mint}]
    assert not any("concentration" in a["id"] or "过于集中" in a["label"] for a in pool)
    result = asyncio.run(module.plan_contextual_follow_up_actions(**args, use_llm=False))
    assert [a["id"] for a in result["suggestions"]] == [a["id"] for a in pool]


@pytest.mark.parametrize("holdings,expected_tier,expected_count,expected_sol", [
    ([], "empty", 0, False),
    ([{"kind": "native", "symbol": "SOL", "amount_human": "0"}], "empty", 0, False),
    ([{"kind": "native", "symbol": "SOL", "amount_human": "0.25", "usd_estimate": "40"}], "single_token", 1, True),
    ([{"kind": "token", "symbol": "PUMP", "mint": PUMP, "amount_human": "282.277038"}], "single_token", 1, False),
    (
        [
            {"kind": "native", "symbol": "SOL", "amount_human": "0.25", "usd_estimate": "40"},
            {"kind": "token", "symbol": "PUMP", "mint": PUMP, "amount_human": "282.277038", "usd_estimate": "1.24"},
        ],
        "multi_token",
        2,
        True,
    ),
])
def test_selector_prompt_context_includes_sanitized_wallet_state_only(
    monkeypatch, holdings, expected_tier, expected_count, expected_sol,
):
    calls = mock_provider(monkeypatch, lambda p: {"action_ids": [p["candidates"][0]["id"]], "dismissed_ids": []})
    prof = SimpleNamespace(
        user_id="addr_sol_9UWXsecretAddressForTest",
        notes="secret-note-must-not-leak",
        wallet_connections=[{"chain_id": "solana", "address": "9UWXsecretAddressForTest"}],
        wallet_tokens_snapshot={"solana:9UWXsecretAddressForTest": holdings},
    )
    args = semantic_scenario(show_portfolio=True, focus_symbols=[], focus_mints=[], follow_up_topics=["balance"])
    args.update(intent_name="balance_query", profile=prof, history=[])
    asyncio.run(module.plan_contextual_follow_up_actions(**args))
    context = calls["context"]
    assert context["wallet_state"] == {
        "holding_count": expected_count,
        "wallet_tier": expected_tier,
        "has_sol": expected_sol,
    }
    raw_prompt = calls["request"]["messages"][-1]["content"]
    assert "9UWXsecretAddressForTest" not in raw_prompt
    assert "secret-note-must-not-leak" not in raw_prompt
    assert "0.25" not in raw_prompt
    assert "282.277038" not in raw_prompt
    assert "wallet_tier" in calls["request"]["messages"][0]["content"]
    assert "single_token" in calls["request"]["messages"][0]["content"]


def test_unverified_truncated_symbol_holdings_preserve_accurate_tier_and_avoid_crash():
    nameless_only = SimpleNamespace(
        wallet_tokens_snapshot={
            "solana:9UWXtest": [
                {"kind": "token", "symbol": "7xKXtg2C…", "mint": PUMP, "amount_human": "1000"},
            ]
        }
    )
    assert module._sanitized_wallet_state(nameless_only) == {
        "holding_count": 1,
        "wallet_tier": "single_token",
        "has_sol": False,
    }
    single_args = semantic_scenario(show_portfolio=True, focus_symbols=[], focus_mints=[], follow_up_topics=["balance"])
    single_args.update(intent_name="balance_query", profile=nameless_only)
    single_pool = semantic_pool(single_args)
    assert [a["id"] for a in single_pool] == [
        "wallet_fee_reserve",
        "wallet_recent_activity",
        "wallet_unpriced",
        "open_discover",
    ]
    assert not any(a["id"] == "deposit_sol" for a in single_pool)

    sol_plus_nameless = SimpleNamespace(
        wallet_tokens_snapshot={
            "solana:9UWXtest": [
                {"kind": "native", "symbol": "SOL", "amount_human": "0.5", "usd_estimate": "75"},
                {"kind": "token", "symbol": "7xKXtg2C…", "mint": PUMP, "amount_human": "1000"},
            ]
        }
    )
    assert module._sanitized_wallet_state(sol_plus_nameless) == {
        "holding_count": 2,
        "wallet_tier": "multi_token",
        "has_sol": True,
    }
    multi_args = semantic_scenario(show_portfolio=True, focus_symbols=[], focus_mints=[], follow_up_topics=["balance"])
    multi_args.update(intent_name="balance_query", profile=sol_plus_nameless)
    multi_pool = semantic_pool(multi_args)
    assert [a["id"] for a in multi_pool] == [
        "wallet_concentration",
        "wallet_pnl_coverage",
        "wallet_recent_activity",
        "wallet_fee_reserve",
        "wallet_unpriced",
    ]


def test_empty_wallet_core_balance_query_offers_onboarding_while_unknown_symbol_does_not():
    empty_profile = SimpleNamespace(wallet_tokens_snapshot={})
    sol_balance_args = semantic_scenario(
        show_portfolio=False, focus_symbols=["SOL"], focus_mints=[], follow_up_topics=["balance"],
    )
    sol_balance_args.update(intent_name="balance_query", profile=empty_profile)
    sol_ids = [a["id"] for a in semantic_pool(sol_balance_args)]
    assert sol_ids == [
        "deposit_sol",
        "wallet_first_deposit_fees",
        "wallet_deposit_guide",
        "open_discover",
        "portfolio",
    ]

    unknown_args = semantic_scenario(
        show_portfolio=False, focus_symbols=["UNKNOWN"], focus_mints=[], follow_up_topics=["balance"],
    )
    unknown_args.update(intent_name="balance_query", profile=empty_profile)
    assert [a["id"] for a in semantic_pool(unknown_args)] == ["portfolio"]


def test_multi_token_portfolio_card_with_pnl_and_concentration_topics_does_not_leak_token_methods():
    args = semantic_scenario(
        show_portfolio=True,
        focus_symbols=[],
        focus_mints=[],
        follow_up_topics=["pnl", "concentration"],
    )
    args["intent_name"] = "portfolio_analysis"
    pool = semantic_pool(args)
    assert [a["id"] for a in pool] == [
        "wallet_concentration",
        "wallet_pnl_coverage",
        "wallet_recent_activity",
        "wallet_fee_reserve",
        "wallet_unpriced",
    ]


def test_single_token_non_card_portfolio_analysis_avoids_concentration_and_keeps_quote_preview():
    single_sol = SimpleNamespace(
        wallet_tokens_snapshot={
            "solana:9UWXtest": [{"kind": "native", "symbol": "SOL", "amount_human": "0.5", "usd_estimate": "75"}],
        }
    )
    args = semantic_scenario(
        show_portfolio=False,
        focus_symbols=[],
        focus_mints=[],
        follow_up_topics=["concentration", "pnl"],
    )
    args.update(intent_name="portfolio_analysis", profile=single_sol)
    pool = semantic_pool(args)
    assert [a["id"] for a in pool] == [
        f"wallet_swap_quote_preview:{SOL}",
        "wallet_fee_reserve",
        "wallet_staking_check",
        "open_discover",
        "portfolio",
    ]
    assert not any("concentration" in a["id"] for a in pool)


def test_selector_source_reports_gemini_flash_for_gemini_provider(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.Ab8_synthetic_gemini_key_value_123456")

    class _FakeResp:
        def __init__(self, content: str):
            self.choices = [
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content=content),
                )
            ]
            self.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15)

    class _FakeClient:
        def __init__(self):
            class _Completions:
                @staticmethod
                async def create(**kwargs):
                    payload = json.loads(kwargs["messages"][-1]["content"])
                    return _FakeResp(
                        json.dumps({"action_ids": [payload["candidates"][0]["id"]]})
                    )

            self.chat = SimpleNamespace(completions=_Completions())

        async def close(self):
            return None

    monkeypatch.setattr(module, "_get_pooled_selector_client", lambda *_a, **_k: _FakeClient())
    result = asyncio.run(
        module.plan_contextual_follow_up_actions(
            **{
                "user_message": "看看我钱包里 SOL 够不够网络费",
                "assistant_reply": "SOL 余额可以覆盖单次基础网络费。",
                "intent_name": "balance_query",
                "profile": SimpleNamespace(
                    wallet_tokens_snapshot={
                        "solana": [{"symbol": "SOL", "mint": SOL, "amount_human": "1.2", "usd_estimate": 150}]
                    }
                ),
                "asset_refs": [],
                "history": [],
            }
        )
    )
    assert result["source"] == "gemini_flash"
    assert result["model"] == "gemini-3.5-flash-lite"
