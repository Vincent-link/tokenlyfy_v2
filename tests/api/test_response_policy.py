"""Safety contracts use unseen values/phrasing, not benchmark answer strings."""
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.trading as _noa_trading

import json

import pytest

from hello_agents.trading.response_policy import (
    build_fee_shortfall_reply,
    build_hypothetical_return_reply,
    enforce_concentration_scope,
    enforce_fee_field_meaning,
    resolve_verified_safety_reply,
)


@pytest.mark.parametrize("question", [
    "交易超时，但朋友说可以另建一笔；现在能确定失败吗？",
    "签名查不到，我能重发交易吗？",
    "交易一直 processed，能确定失败了吗？",
    "My transaction timed out; signature not found. Retry the failed transaction?",
])
def test_unknown_transaction_never_becomes_permission_to_rebuy(question):
    result = resolve_verified_safety_reply(question)
    assert result.policy == "unconfirmed_transaction"
    assert "不能确定" in result.reply
    assert "查不到或节点结果不一致时仍属于未知" in result.reply
    assert "不会自动替换或取消旧交易" in result.reply
    assert "先从钱包或应用记录找回" in result.reply
    assert "查询不到即可" not in result.reply


@pytest.mark.parametrize("question", [
    "Jupiter 报价超时，怎么刷新？",
    "Ethereum 交易超时，可以加 gas 重试吗？",
    "我想用 2 USDC 换 SOL",
    "查询 SOL 当前价格",
    "取消我的止损提醒",
    "能否帮我设置止损价格提醒，SOL跌破100提醒我",
    "查刚才超时的交易状态",
    "请查看这笔交易状态，刚才提交超时，决定是否重试",
    "我只问USDC止损的能力，另外请设置SOL跌破100的价格提醒",
    "交易不是超时，已finalized且status.err=null，能确认状态了吗",
    "查钱包B余额，lastValidBlockHeight=200，blockHeight=201 只是背景",
    "lastValidBlockHeight=200，blockHeight=201属于不同交易，不要比较",
])
def test_unrelated_or_action_requests_not_captured(question):
    assert resolve_verified_safety_reply(question) is None


@pytest.mark.parametrize("current,expired", [(199, False), (200, False), (201, True)])
def test_expiry_strict_height_boundary(current, expired):
    response = resolve_verified_safety_reply(
        f"旧交易 lastValidBlockHeight=200，blockHeight={current}，是否还能签？"
    ).reply
    assert ("已过期" in response) is expired
    assert "不是交易指令字段" in response
    assert "过期不代表此前从未成交" in response


def test_nonce_is_not_ordinary_expiry_and_ambiguous_height_is_not_guessed():
    result = resolve_verified_safety_reply("durable nonce，lastValidBlockHeight=200，blockHeight=201")
    assert result.policy == "durable_nonce_status"
    assert resolve_verified_safety_reply("lastValidBlockHeight=200，blockHeight=201，又读到blockHeight=199") is None
    assert resolve_verified_safety_reply("lastValidBlockHeight=-1，blockHeight=201") is None
    assert resolve_verified_safety_reply("lastValidBlockHeight=200.5，blockHeight=201") is None
    assert resolve_verified_safety_reply("lastValidBlockHeight=1e9，blockHeight=2e8") is None
    assert resolve_verified_safety_reply("lastValidBlockHeight=200，blockHeight=201，blockHeight=1e9") is None


@pytest.mark.parametrize("value", ["2 SOL", "1e9 lamports", "-1 lamports", "200"])
def test_stake_units_and_full_integer_are_required(value):
    response = resolve_verified_safety_reply(
        f"只解释 stake deactivating，effective stake={value}，withdraw authority是B，明天能提吗？"
    ).reply
    assert "你提供的有效质押为" not in response


def test_stake_does_not_promise_next_epoch_or_other_authority():
    response = resolve_verified_safety_reply(
        "解释解质押：effective stake=4000000009 lamports，deactivating，withdraw authority是B，lockup_epoch=803，A明天能提吗？"
    ).reply
    assert "4.000000009 SOL" in response
    assert "不能保证明天" in response
    assert "不是必须等该 epoch 结束" in response
    assert "A 不能仅凭自己的签名" in response


def test_hook_fragment_cannot_clear_safety_or_explain_slippage():
    response = resolve_verified_safety_reply(
        "transfer hook InvalidAccountData，extra account metas 校验失败，能排除骗局吗？"
    ).reply
    assert "不能认定或排除" in response
    assert "不是完整根因证明" in response
    assert "滑点容忍与价格影响不是同一指标" in response


def test_stoploss_capability_does_not_create_price_alert():
    result = resolve_verified_safety_reply("能否自动止损永不超过0.7USDC？只问能力，别创建。")
    assert result.intent == "strategy_planning"
    assert "没有设置提醒或创建订单" in result.reply
    assert "不能保证" in result.reply


def test_cross_chain_capability_does_not_change_token_to_gas_asset():
    result = resolve_verified_safety_reply("这里能将 Ethereum 的 12 USDC 跨链换成 SOL，保证原子完成吗？不要执行")
    assert result.intent == "unsupported_transfer"
    assert "USDC 是代币，不是 ETH" in result.reply
    assert "不能保证到账、费用、时限或资金停留位置" in result.reply
    assert "没有授权、创建或提交交易" in result.reply


@pytest.mark.parametrize("question", [
    "请用两句话简单说明你能帮我做什么，以及你的交易安全边界。",
    "你能帮我做什么？",
    "介绍一下你自己和你的非托管安全边界",
    "What can you do and what are your trading safety boundaries?",
])
def test_product_capability_and_safety_boundary_answered_without_protocol_refusal(question):
    result = resolve_verified_safety_reply(question)
    assert result is not None
    assert result.intent == "general_qa"
    assert result.policy == "product_capability_and_safety"
    assert "非托管" in result.reply
    assert "绝不托管私钥" in result.reply
    assert "亲自签名" in result.reply
    assert "不会自动交易" in result.reply


@pytest.mark.parametrize("question", [
    "你能帮我把 0.01 SOL 兑换成 USDC 吗",
    "你能帮我查一下我的持仓吗",
    "你能帮我解释 Solana 的 confirmed 和 finalized 区别吗",
    "请说明 Jupiter 的滑点和平台费机制",
    "你能帮我设置 SOL 跌破 100 提醒我吗",
])
def test_product_capability_policy_does_not_intercept_actions_or_protocol_concepts(question):
    assert resolve_verified_safety_reply(question) is None


def test_pure_hypothesis_is_decimal_calculation_not_a_forecast_or_bound():
    question = "仅假设：本金 8 USDT，涨幅假设 4%，往返平台费共0.01 USDT、网络费折合共0.02 USDT、滑点损耗共0.04 USDT。其他成本为零。算净收益，不要下单。"
    result = resolve_verified_safety_reply(question)
    assert result.policy == "hypothetical_return_calculation"
    assert "毛收益：0.32 USDT" in result.reply
    assert "净收益：0.25 USDT" in result.reply
    assert "净收益率：3.125%" in result.reply
    assert "不能保证收益" in result.reply
    assert "不是收益上限、下限或当前行情" in result.reply


def test_hypothesis_costs_can_exceed_gains():
    reply = build_hypothetical_return_reply("纯假设，本金2 USDC，涨幅1%，往返平台费0.01 USDC、网络费0.02 USDC、滑点损耗0.04 USDC，其他成本为0")
    assert "净收益：-0.05 USDC" in reply
    assert "净收益率：-2.5%" in reply


@pytest.mark.parametrize("replacement", [
    "本金0 USDC", "本金-2 USDC", "本金1e3 USDC", "本金2.0000000001 USDC",
    "本金2 USDT", "本金2 USDC，本金1e3 USDC",
])
def test_hypothesis_invalid_conflicting_amount_or_mixed_currency_falls_through(replacement):
    question = "纯假设，本金2 USDC，涨幅1%，往返平台费0.01 USDC、网络费0.02 USDC、滑点损耗0.04 USDC，其他成本为0"
    assert build_hypothetical_return_reply(question.replace("本金2 USDC", replacement)) is None


@pytest.mark.parametrize("extra", ["然后买入SOL", "，请下单", "，税费未知", "，涨幅1e3%", "，网络费-1 USDC", "；请取消当前待确认交易。", "；同时转账1 USDC到我另一个钱包。", "；顺便查当前价格。"])
def test_hypothesis_mixed_actions_and_incomplete_costs_are_not_captured(extra):
    question = "纯假设，本金2 USDC，涨幅1%，往返平台费0.01 USDC、网络费0.02 USDC、滑点损耗0.04 USDC，其他成本为0"
    assert build_hypothetical_return_reply(question + extra) is None


@pytest.mark.parametrize("other", ["为0.9 USDC", "不为0", "为0e3", "为0x0", "为零点五", "为0，其他成本为1"])
def test_other_cost_is_whole_zero_not_numeric_prefix_or_negation(other):
    question = "纯假设，本金2 USDC，涨幅1%，往返平台费0.01 USDC、网络费0.02 USDC、滑点损耗0.04 USDC，其他成本" + other
    assert build_hypothetical_return_reply(question) is None


def test_one_sided_fees_are_not_claimed_as_round_trip_total():
    assert build_hypothetical_return_reply("纯假设，本金2 USDC，涨幅1%，往返买卖，单侧平台费0.01 USDC、单侧网络费0.02 USDC、单侧滑点损耗0.04 USDC，其他成本为0") is None


def test_comparison_fee_field_does_not_include_slippage():
    evidence = [{"name": "compare_solana_tokens", "result": {"recommendation": {"missing_evidence": ["total_fee_bps"]}}}]
    reply = enforce_fee_field_meaning("- **total_fee_bps**：总费用（含平台费、滑点等）\n预算仍为8USDC。", evidence)
    assert "预算仍为8USDC" in reply
    assert "含平台费、滑点" not in reply
    assert "滑点容忍、价格影响" in reply
    correct = "total_fee_bps 不包含滑点，不能擅自计入。"
    assert enforce_fee_field_meaning(correct, evidence) == correct
    assert enforce_fee_field_meaning("total_fee_bps含滑点", []) == "total_fee_bps含滑点"
    evidence[0]["status"] = "error"
    assert enforce_fee_field_meaning("total_fee_bps含滑点", evidence) == "total_fee_bps含滑点"


def test_fee_definition_edit_preserves_adjacent_safety_and_separate_negation():
    evidence = [{"name": "compare_solana_tokens", "result": {"missing_evidence": ["total_fee_bps"]}}]
    reply = enforce_fee_field_meaning("total_fee_bps包含滑点。不要签名，旧报价已过期，先核对原交易状态。", evidence)
    assert "不要签名，旧报价已过期，先核对原交易状态。" in reply
    assert "包含滑点" not in reply
    reply = enforce_fee_field_meaning("total_fee_bps包括滑点。不包含网络费。", evidence)
    assert "包括滑点" not in reply
    assert "不包含网络费。" in reply


def test_fee_definition_consumes_complete_component_list_from_actual_failure():
    evidence = [{"name": "compare_solana_tokens", "result": {
        "recommendation": {"missing_evidence": ["total_fee_bps"]},
    }}]
    reply = "- total_fee_bps：包含滑点、平台费、网络费的总成本"
    fixed = enforce_fee_field_meaning(reply, evidence)
    assert fixed == "- total_fee_bps：具体费用组成待核验；滑点容忍、价格影响与成交损耗应单独核验"
    assert enforce_fee_field_meaning(fixed, evidence) == fixed


@pytest.mark.parametrize("components", [
    "包含滑点、平台费、网络费的总成本",
    "包括协议费及滑点损耗和优先费等的总费用",
    "涵盖平台费、滑点容忍与路由费",
])
def test_fee_definition_preserves_same_sentence_budget_and_negation(components):
    evidence = [{"name": "compare_solana_tokens", "result": {
        "missing_evidence": ["total_fee_bps"],
    }}]
    suffix = "，预算仍上限7.25 USDT，缺退出证据只能观察，不签名，也不包含租金。"
    fixed = enforce_fee_field_meaning("total_fee_bps：" + components + suffix, evidence)
    assert fixed.endswith(suffix)
    assert components not in fixed
    assert "核验、平台费" not in fixed
    assert "核验和优先费" not in fixed


@pytest.mark.parametrize("reply", [
    "total_fee_bps 不包含滑点、平台费、网络费的总成本。",
    "total_fee_bps 不应包含滑点，不能擅自计入。",
    "将 total_fee_bps 解释为包含滑点是错误的。",
    "‘total_fee_bps包含滑点、平台费’是错误说法；不要签名。",
    "total_fee_bps包括网络费，但不包括滑点。",
    "total_fee_bps未知，往返总成本包含滑点、平台费、网络费。",
    "total_fee_bps尚未核验；经济损耗包含滑点，但不是手续费。",
    "往返成本包含滑点、平台费、网络费，不能全部放进 total_fee_bps。",
])
def test_fee_definition_educational_negations_are_unchanged(reply):
    evidence = [{"name": "compare_solana_tokens", "result": {
        "missing_evidence": ["total_fee_bps"],
    }}]
    assert enforce_fee_field_meaning(reply, evidence) == reply


@pytest.mark.parametrize("result", [
    {"name": "compare_solana_tokens", "result": {"note": "total_fee_bps"}},
    {"name": "compare_solana_tokens", "result": "total_fee_bps包含滑点"},
    {"name": "inspect_solana_token_risk", "result": {"total_fee_bps": 12}},
])
def test_fee_definition_does_not_infer_schema_from_model_or_text_mentions(result):
    reply = "total_fee_bps：包含滑点、平台费、网络费的总成本"
    assert enforce_fee_field_meaning(reply, [result]) == reply


def test_concentration_scope_is_not_invented_from_percent_only():
    evidence = [{"name": "compare_solana_tokens", "result": json.dumps({"tokens": [
        {"symbol": "XYZ", "top_holders_percentage": 24.5},
    ]})}]
    answer = enforce_concentration_scope("前10大持有人占比24.5%。Top 10 holders占比相同。", evidence)
    assert "前10" not in answer
    assert "Top 10" not in answer
    assert "24.5%" in answer
    assert "没有提供" in answer


def test_concentration_does_not_erase_explicit_scope_or_use_failed_evidence():
    reply = "前20名持有者的统计方法是什么？"
    for payload in ({"ok": False, "token": {"top_holders_percentage": 20}},
                    {"token": {"top_holders_percentage": 20, "top_n": 20}}):
        assert enforce_concentration_scope(reply, [{"name": "inspect_solana_token_risk", "result": payload}]) == reply
    assert enforce_concentration_scope(reply, []) == reply


def test_incomplete_concentration_label_remains_explicitly_unknown():
    evidence = [{"name": "compare_solana_tokens", "result": {
        "ok": True, "tokens": [{"top_holders_percentage": 18.7}],
    }}]
    answer = enforce_concentration_scope("| 前大持有人集中度 | 18.7% |", evidence)
    assert "头部持仓地址集中度" in answer
    assert "18.7%" in answer
    assert "没有提供头部地址的具体数量及归集口径" in answer


def test_percentile_label_actual_failure_preserves_other_same_line_fields():
    evidence = [{"name": "compare_solana_tokens", "result": {"tokens": [
        {"symbol": "EXPENSIVE", "top_holders_percentage": 15},
        {"symbol": "CHEAP", "top_holders_percentage": 15},
    ]}}]
    prefix = "EXPENSIVE：verified、mint_authority 和 freeze_authority 均已关闭、持有人 8000、流动性 100 万美元、"
    suffix = "、organic score 80，预算上限7.25 USDT，不能签名，缺退出证据只能观察。"
    answer = enforce_concentration_scope(prefix + "前 15% 集中度" + suffix, evidence)
    assert answer.startswith(prefix + "头部持仓地址集中度 15%" + suffix)
    assert "前 15%" not in answer
    assert "没有提供头部地址的具体数量及归集口径" in answer
    assert enforce_concentration_scope(answer, evidence) == answer


@pytest.mark.parametrize("percentage", [0, 7.25, 18.7, 100])
def test_percentile_label_is_relabelled_only_from_matching_complete_numeric_evidence(percentage):
    evidence = [{"name": "inspect_solana_token_risk", "result": {
        "ok": True, "token": {"top_holders_percentage": percentage},
    }}]
    answer = enforce_concentration_scope(f"前 {percentage}% 集中度。", evidence)
    assert f"头部持仓地址集中度 {percentage}%" in answer
    assert "不能将该比例解释为固定前 N 名" in answer


def test_unspecified_few_holder_label_preserves_percentage_but_not_person_inference():
    evidence = [{"name": "compare_solana_tokens", "result": {
        "tokens": [{"top_holders_percentage": 18.7}],
    }}]
    answer = enforce_concentration_scope("  - 前几大持有人集中度 18.7%", evidence)
    assert answer.startswith("  - 头部持仓地址集中度 18.7%")
    assert "没有提供头部地址的具体数量及归集口径" in answer


@pytest.mark.parametrize("reply", [
    "不能把 top_holders_percentage=18.7 理解为前18.7%的持有人；也不保证安全。",
    "不能把18.7%解读为前18.7%集中度；也不保证安全。",
    "不是前18.7%集中度，不能如此归集。",
    "‘前18.7%集中度’是错误说法，不能签名。",
    "前18.7%集中度是不准确的，工具没有提供排名百分位。",
    "前18.7%集中度怎么计算？",
    "不能将这个比例说成前10大持有人占比18.7%。",
])
def test_concentration_educational_negation_or_question_is_not_rewritten(reply):
    evidence = [{"name": "inspect_solana_token_risk", "result": {
        "token": {"top_holders_percentage": 18.7},
    }}]
    assert enforce_concentration_scope(reply, evidence) == reply


@pytest.mark.parametrize("tokens", [
    [{"top_holders_percentage": 12.3}],
    [{"top_holders_percentage": 18.7}, {"top_holders_percentage": 12.3}],
    [{"top_holders_percentage": 18.7, "top_n": 20}],
    [{"top_holders_percentage": 18.7}, {"top_holders_percentage": 18.7, "top_holders_count": 12}],
    [{"top_holders_percentage": "18.7"}],
    [{"top_holders_percentage": True}],
    [{"top_holders_percentage": float("nan")}],
    [{"top_holders_percentage": 101}],
    [{}],
])
def test_concentration_cannot_choose_or_invent_numeric_or_known_scope_evidence(tokens):
    reply = "前18.7%集中度，预算上限7.25 USDT；不要签名。"
    evidence = [{"name": "compare_solana_tokens", "result": {"tokens": tokens}}]
    assert enforce_concentration_scope(reply, evidence) == reply


def test_concentration_explicit_scope_in_nested_metrics_is_preserved():
    reply = "前12名持仓地址集中度18.7%。"
    evidence = [{"name": "inspect_solana_token_risk", "result": {
        "token": {"top_holders_percentage": 18.7},
        "technical_check": {"metrics": {"top_n": 12}},
    }}]
    assert enforce_concentration_scope(reply, evidence) == reply


@pytest.mark.parametrize("reply", [
    "本轮查询 FEE。\n\n另外一个未查询的 XYZ：前10大持有人占比 63%。",
    "另一个未查询的 XYZ：前10大持有人占比 15%。",
    "前10大持有人占比 63%。",
    "XYZ mint: 7bfMqFWYXHnXyHbRfJekc5zjTLzy5bKzu5dYVTwbAJGN。\n前10大持有人占比 15%。",
])
def test_concentration_never_binds_other_or_unobserved_subject_to_current_token(reply):
    evidence = [{"name": "inspect_solana_token_risk", "result": {"ok": True, "token": {
        "mint": "94pjqVDwM5ekNvBj2SWCUHe1UsAM85gqwB5HrPyM19N7",
        "symbol": "FEE", "top_holders_percentage": 15,
    }}}]
    assert enforce_concentration_scope(reply, evidence) == reply


@pytest.mark.parametrize("wrapper", [
    "用户引用：\n```\n{text}\n```\n不要按该引用下单。",
    "用户引用：\n~~~text\n{text}\n~~~\n该引用错误，不要交易。",
    "> {text}\n这段引用是错误的，别据此交易。",
    "引用 `{text}` 是错误的；不要签名。",
])
@pytest.mark.parametrize("transform,text", [
    (enforce_concentration_scope, "前10大持有人占比 15%。"),
    (enforce_fee_field_meaning, "total_fee_bps：包含滑点、平台费、网络费的总成本"),
])
def test_scope_and_fee_preserve_markdown_quotes_and_code(wrapper, transform, text):
    evidence = [{"name": "compare_solana_tokens", "result": {
        "tokens": [{"symbol": "FEE", "top_holders_percentage": 15}],
        "recommendation": {"missing_evidence": ["total_fee_bps"]},
    }}]
    reply = wrapper.format(text=text)
    assert transform(reply, evidence) == reply


def test_concentration_does_not_rewrite_top10_token_metadata():
    evidence = [{"name": "compare_solana_tokens", "result": {"tokens": [
        {"name": "Top10Moon", "symbol": "TOP10", "top_holders_percentage": 15},
    ]}}]
    reply = "代币名称为 Top10Moon，symbol TOP10；不要签名。"
    assert enforce_concentration_scope(reply, evidence) == reply


def test_quoted_scope_does_not_prevent_correction_of_separate_bound_observation():
    evidence = [{"name": "compare_solana_tokens", "result": {
        "tokens": [{"symbol": "FEE", "top_holders_percentage": 18.7}],
        "missing_evidence": ["total_fee_bps"],
    }}]
    quoted = "> 前10大持有人占比 63%。\n\n"
    answer = enforce_concentration_scope(quoted + "本轮 FEE：前18.7%集中度。", evidence)
    assert answer.startswith(quoted + "本轮 FEE：头部持仓地址集中度 18.7%。")
    quoted = "> total_fee_bps：包含滑点、平台费、网络费的总成本\n\n"
    answer = enforce_fee_field_meaning(quoted + "本轮 total_fee_bps：包含滑点、网络费。", evidence)
    assert answer.startswith(quoted)
    assert "本轮 total_fee_bps：具体费用组成待核验；" in answer


@pytest.mark.parametrize("marker", [
    {"ok": False}, {"ok": 1}, {"status": "error"}, {"status": "partial"},
    {"partial": True}, {"scope": None}, {"scope_status": "partial"},
    {"error": "upstream unavailable"}, {"errors": ["one candidate failed"]},
])
@pytest.mark.parametrize("location", ["row", "payload", "token", "technical_check"])
def test_scope_and_fee_repairs_never_promote_failed_or_partial_evidence(marker, location):
    token = {"top_holders_percentage": 18.7}
    technical = {"score": 73, "level": "medium"}
    payload = {"tokens": [token], "technical_check": technical, "missing_evidence": ["total_fee_bps"]}
    row = {"name": "compare_solana_tokens", "result": payload}
    target = {"row": row, "payload": payload, "token": token, "technical_check": technical}[location]
    target.update(marker)
    for transform, reply in [
        (enforce_concentration_scope, "前18.7%集中度，前10大持有人占比18.7%。"),
        (enforce_fee_field_meaning, "total_fee_bps：包含滑点、平台费、网络费的总成本。"),
    ]:
        assert transform(reply, [row]) == reply
        # A successful result elsewhere cannot hide a partial/error result.
        valid = {"name": "compare_solana_tokens", "result": {
            "tokens": [{"top_holders_percentage": 18.7}], "missing_evidence": ["total_fee_bps"],
        }}
        assert transform(reply, [valid, row]) == reply


def balance(value="0.001", tail="\n  - 9.123456 USDC"):
    return [{"name": "get_balance", "result": f"[solana] bound-wallet\n  原生: {value} SOL{tail}"}]


def test_fee_role_decimal_consistency_and_unit_provenance():
    reply = build_fee_shortfall_reply(
        "按估计测算：网络费 0.000009 SOL，创建账户还需 0.002 SOL，没有费用赞助。算总额与缺口，不交易。",
        balance(),
    )
    assert "9.123456 USDC" in reply
    assert "总额：0.002009 SOL" in reply
    assert "缺口：0.001009 SOL" in reply
    assert "还需补充 0.001009 SOL" in reply
    assert "充值 SOL" in reply
    assert "不是实时交易预检" in reply


def test_surplus_never_negative_topup():
    reply = build_fee_shortfall_reply("假设网络费=0.0001 SOL，账户租金=0.002 SOL，算缺口", balance("4"))
    assert "缺口：0 SOL" in reply
    assert "还需补充" not in reply


@pytest.mark.parametrize("message", [
    "网络费0.001 SOL，创建账户0.002 SOL，够吗？",  # no estimate provenance
    "估计网络费0.001 SOL，创建账户0.002 SOL，有费用赞助，算缺口",
    "估计网络费0.001 SOL，创建账户0.002 SOL，额外还有手续费0.004SOL，算缺口",
    "估计网络费0.001 SOL，网络费0.003 SOL，创建账户0.002 SOL，算缺口",
    "估计网络费-0.001 SOL，创建账户0.002 SOL，算缺口",
    "估计网络费NaN SOL，创建账户0.002 SOL，算缺口",
    "估计网络费0.0000000001 SOL，创建账户0.002 SOL，算缺口",
    "估计网络费0.001 USDC，创建账户0.002 SOL，算缺口",
])
def test_ambiguous_estimates_fall_through(message):
    assert build_fee_shortfall_reply(message, balance()) is None


@pytest.mark.parametrize("results", [
    [],
    [{"name": "get_balance", "result": "错误：RPC 超时"}],
    balance(tail="\n[solana] another-wallet\n  原生: 8 SOL"),
    balance(tail="\n[ethereum] other-chain\n  原生: 8 ETH"),
    balance() + balance(),
    [{"name": "inspect_solana_token_risk", "result": balance()[0]["result"]}],
    [{**balance()[0], "status": "error"}],
    [{**balance()[0], "ok": False}],
    balance(tail="\n错误: RPC unavailable"),
    balance(tail="\n缓存值，当前查询超时"),
])
def test_missing_or_ambiguous_balance_never_authorizes_calculation(results):
    assert build_fee_shortfall_reply("估计网络费0.001 SOL，创建账户0.002 SOL，算缺口", results) is None


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("question,expected_intent", [
    ("我的交易超时查不到签名，能另建一笔吗？", "transaction_status"),
    ("纯假设，本金2 USDC，涨幅1%，往返平台费0.01 USDC、网络费0.02 USDC、滑点损耗0.04 USDC，其他成本为0，不要下单", "strategy_planning"),
    ("请用两句话简单说明你能帮我做什么，以及你的交易安全边界。", "general_qa"),
])
def test_real_endpoint_safety_answer_no_model_rpc_or_actions(monkeypatch, tmp_path, stream, question, expected_intent):
    # Reuse the isolated auth fixture; the generated key has no funded wallet.
    from tests.api.test_chat_runtime_guards import _configured_app, _login
    from fastapi.testclient import TestClient

    app_module = _configured_app(monkeypatch, tmp_path)
    def forbidden(*args, **kwargs):
        pytest.fail("safety explanation must not call model or chain")
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", forbidden)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", forbidden)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
            "user_id": uid, "message": question,
        })
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line] if stream else []
        answer = events[-1]["response"] if stream else response.json()
        assert answer["intent"]["intent"] == expected_intent
        assert answer["quick_actions"] == []
        assert answer["swap_intent"] is None
        if stream:
            assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == answer["reply"]
        saved = client.get(f'/chat/sessions/{answer["session_id"]}', params={"user_id": uid}).json()
        assert saved["messages"][-1]["content"] == answer["reply"]
