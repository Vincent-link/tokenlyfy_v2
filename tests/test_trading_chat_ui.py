"""任意精确 mint swap intent 与聊天正则解析。"""

from hello_agents.api.trading_chat_ui import (
    build_safe_follow_up_actions,
    classify_swap_follow_up,
    enforce_reply_ui_contract,
    hydrate_legacy_swap_intents,
    parse_solana_swap_intent,
    repair_ungrounded_history_actions,
    resolve_chat_swap_intent,
    resolve_chat_price_alert,
    resolve_chat_price_alert_clarification,
    trusted_asset_refs_from_tool_result,
    user_context_allows_deposit_guidance,
)
from hello_agents.trading.schemas import (
    JUP_MINT,
    SOL_MINT,
    USDC_MINT,
    USDT_MINT,
    normalize_swap_intent,
)

BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6H8AdbB2qfEJj4WG"
CATE_MINT = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
STONK_MINT = "6GmAFSYs4gk3FDao5FzzySQpPZaWsa4rUJHacpMpUNgx"


def test_greeting_capability_copy_never_fabricates_candidate_comparison_action():
    actions = build_safe_follow_up_actions(
        user_message="hi",
        assistant_reply=(
            "我可以查询余额、做风险提示、发现并推荐 Solana 候选资产，"
            "也可以解释筛选指标。"
        ),
        intent_name="greeting",
        asset_refs=[],
    )

    assert [action["id"] for action in actions] == ["portfolio", "open_discover"]
    assert all("比较" not in str(action.get("label") or "") for action in actions)
    assert all("本轮候选" not in str(action.get("message") or "") for action in actions)


def test_greeting_actions_are_grounded_in_exact_wallet_snapshot_assets():
    class Profile:
        wallet_tokens_snapshot = {
            "solana:wallet": [
                {
                    "kind": "native",
                    "symbol": "SOL",
                    "amount_human": "0.012961986",
                    "usd_estimate": "1.37",
                },
                {
                    "kind": "token",
                    "symbol": "JUP",
                    "mint": JUP_MINT,
                    "amount_human": "31.444585",
                    "usd_estimate": "8.17",
                },
                {
                    "kind": "token",
                    "symbol": "PUMP",
                    "mint": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
                    "amount_human": "282.277038",
                    "usd_estimate": "1.24",
                },
            ]
        }

    actions = build_safe_follow_up_actions(
        user_message="hi",
        assistant_reply="我随时都在。",
        profile=Profile(),
        intent_name="greeting",
        asset_refs=[],
    )

    rendered = str(actions)
    assert "31.444585 JUP" in rendered
    assert "282.277038 PUMP" in rendered
    assert "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn" in rendered
    assert "[代币" not in rendered and "[数量" not in rendered


def test_swap_card_actions_name_exact_amount_pair_and_mints():
    actions = build_safe_follow_up_actions(
        user_message="用 2 USDC 换 PUMP",
        assistant_reply="已准备交易卡。",
        swap_intent={
            "action": "swap",
            "amount": "2",
            "input_symbol": "USDC",
            "input_mint": USDC_MINT,
            "output_symbol": "PUMP",
            "output_mint": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
            "mode": "exact_in",
        },
        intent_name="swap",
    )

    rendered = str(actions)
    assert "2 USDC" in rendered
    assert "PUMP" in rendered
    assert USDC_MINT in rendered
    assert "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn" in rendered


def test_history_repair_replaces_placeholder_and_generic_actions():
    class Profile:
        wallet_tokens_snapshot = {
            "solana:wallet": [
                {
                    "kind": "token",
                    "symbol": "JUP",
                    "mint": JUP_MINT,
                    "amount_human": "31.444585",
                    "usd_estimate": "8.17",
                },
                {
                    "kind": "token",
                    "symbol": "PUMP",
                    "mint": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
                    "amount_human": "282.277038",
                    "usd_estimate": "1.24",
                },
            ]
        }

    history = [
        {"role": "user", "content": "随时发消息回来", "meta": None},
        {
            "role": "assistant",
            "content": "下一步你可以：帮我查 [代币名] 风险。",
            "meta": {
                "intent": {"intent": "greeting"},
                "asset_refs": [],
                "quick_actions": [
                    {
                        "id": "balance",
                        "label": "✨ 查看链上余额",
                        "kind": "message",
                        "message": "请查询我的最新链上余额",
                    },
                    {
                        "id": "placeholder",
                        "label": "✨ 帮我查 [代币名] 风险",
                        "kind": "message",
                        "message": "帮我查 [代币名] 风险",
                    },
                ],
            },
        },
    ]

    repaired = repair_ungrounded_history_actions(history, profile=Profile())
    rendered = str(repaired[1]["meta"]["quick_actions"])
    assert "31.444585 JUP" in rendered
    assert "282.277038 PUMP" in rendered
    assert "[代币名]" not in rendered


def test_quick_action_normalization_rejects_vague_asset_and_trade_slots():
    from hello_agents.api.trading_chat_ui import _normalize_quick_actions

    normalized = _normalize_quick_actions([
        {"label": "查一下余额", "kind": "message", "message": "查一下余额"},
        {
            "label": "帮我查 [代币名] 风险",
            "kind": "message",
            "message": "帮我查 [代币名] 风险",
        },
        {
            "label": "我要兑换 [数量] [代币] 为 [目标代币]",
            "kind": "message",
            "message": "我要兑换 [数量] [代币] 为 [目标代币]",
        },
        {
            "label": "比较 JUP 和 PUMP",
            "kind": "message",
            "message": "请比较 JUP 和 PUMP 的流动性与风险",
        },
        {
            "label": "换一点 USDC",
            "kind": "message",
            "message": "用 0.05 SOL 换 USDC",
        },
    ])

    assert normalized == []


def test_quick_action_normalization_keeps_exact_mint_bound_research():
    from hello_agents.api.trading_chat_ui import _normalize_quick_actions

    pump_mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    normalized = _normalize_quick_actions([
        {
            "label": "检查 282.277038 PUMP 风险",
            "description": f"PUMP mint {pump_mint}",
            "kind": "message",
            "message": (
                f"请检查 282.277038 PUMP（mint: {pump_mint}）的权限、"
                "流动性、持仓集中度和退出风险"
            ),
        }
    ])

    assert len(normalized) == 1
    assert normalized[0]["message"].count(pump_mint) == 1


def test_discovery_comparison_action_requires_and_names_real_tool_candidates():
    no_results = build_safe_follow_up_actions(
        user_message="帮我发现 Solana 候选资产",
        assistant_reply="资产发现服务暂时没有返回候选列表。",
        intent_name="asset_discovery",
        asset_refs=[],
    )
    assert "compare_candidates" not in {action["id"] for action in no_results}

    hidden_results = build_safe_follow_up_actions(
        user_message="帮我发现 Solana 候选资产",
        assistant_reply="资产发现工具返回了结果，但正文没有展示候选名称。",
        intent_name="asset_discovery",
        asset_refs=[
            {"symbol": "CATE", "mint": CATE_MINT, "source": "discover_solana_assets"},
            {"symbol": "BONK", "mint": BONK_MINT, "source": "discover_solana_assets"},
        ],
    )
    assert "compare_candidates" not in {action["id"] for action in hidden_results}

    grounded = build_safe_follow_up_actions(
        user_message="帮我发现 Solana 候选资产",
        assistant_reply="已返回候选 CATE 和 BONK。",
        intent_name="asset_discovery",
        asset_refs=[
            {"symbol": "CATE", "mint": CATE_MINT, "source": "discover_solana_assets"},
            {"symbol": "BONK", "mint": BONK_MINT, "source": "discover_solana_assets"},
        ],
    )
    assert grounded[0]["id"] == "compare_candidates"
    assert grounded[0]["label"] == "✨ 比较 CATE 和 BONK"
    assert "CATE、BONK" in grounded[0]["message"]


def test_discovery_tool_evidence_overrides_misclassified_portfolio_actions():
    actions = build_safe_follow_up_actions(
        user_message="先帮我筛选候选资产",
        assistant_reply="已返回 CATE 和 BONK。",
        intent_name="portfolio_analysis",
        asset_refs=[
            {"symbol": "CATE", "mint": CATE_MINT, "source": "discover_solana_assets"},
            {"symbol": "BONK", "mint": BONK_MINT, "source": "discover_solana_assets"},
        ],
    )

    assert [action["id"] for action in actions] == [
        "compare_candidates",
        "inspect_candidate",
        "open_discover",
    ]


def test_discovery_actions_do_not_prioritize_explicitly_excluded_candidate():
    actions = build_safe_follow_up_actions(
        user_message="筛选候选",
        assistant_reply="BONK 流动性偏低，建议排除。优先观察 CATE 和 STONK。",
        intent_name="asset_discovery",
        asset_refs=[
            {"symbol": "BONK", "mint": BONK_MINT, "source": "discover_solana_assets"},
            {"symbol": "CATE", "mint": CATE_MINT, "source": "discover_solana_assets"},
            {"symbol": "STONK", "mint": STONK_MINT, "source": "discover_solana_assets"},
        ],
    )

    assert actions[0]["label"] == "✨ 比较 CATE 和 STONK"
    assert "BONK" not in actions[0]["message"]


def test_unresolved_risk_subject_never_creates_this_asset_actions():
    actions = build_safe_follow_up_actions(
        user_message="这个币安全吗？",
        assistant_reply="请先告诉我要检查哪个代币。",
        intent_name="risk_research",
        asset_refs=[],
    )

    assert actions[0]["id"] == "specify_token"
    assert all("该资产" not in str(action) for action in actions)


def test_history_repair_replaces_ungrounded_candidate_action_without_mutating_source():
    history = [
        {"role": "user", "content": "hi", "meta": None},
        {
            "role": "assistant",
            "content": "我也支持发现候选资产。",
            "meta": {
                "intent": {"intent": "greeting"},
                "asset_refs": [],
                "quick_actions": [
                    {
                        "id": "compare_candidates",
                        "label": "比较候选资产",
                        "kind": "message",
                        "message": "请比较本轮候选资产",
                    }
                ],
            },
        },
    ]

    repaired = repair_ungrounded_history_actions(history)
    assert [action["id"] for action in repaired[-1]["meta"]["quick_actions"]] == [
        "portfolio",
        "open_discover",
    ]
    assert repaired[-1]["meta"]["actions_source"] == "deterministic_repair"
    assert history[-1]["meta"]["quick_actions"][0]["id"] == "compare_candidates"


def test_reply_ui_contract_removes_actions_for_nonexistent_quote_card():
    reply = """获得：按当前价约 $0.98 等值 SOL（实际到账以对话内报价为准）

操作说明：
1. 请点击我这边报价气泡里的「查看报价」，在对话内核对到账数量、滑点与平台费；
2. 网络费由你的钱包支付；
3. 确认无误后，由你当前选择的 Solana 钱包签名上链。

请先点「查看报价」核对，确认到账数量没问题后再签名。"""

    cleaned = enforce_reply_ui_contract(reply, has_swap_card=False)

    assert "报价气泡" not in cleaned
    assert "请先点" not in cleaned
    assert "实际到账以对话内报价为准" not in cleaned
    assert "仅为估算，不是可执行报价" in cleaned
    assert "另发一条包含金额、输入资产和输出资产" in cleaned
    assert "网络费由你的钱包支付" in cleaned
    assert "2. 网络费" not in cleaned


def test_reply_ui_contract_keeps_real_card_instructions():
    reply = "请核对交易卡中的报价，再点击「确认交易」。"
    assert enforce_reply_ui_contract(reply, has_swap_card=True) == reply


def test_readonly_answer_does_not_turn_removed_fake_signing_into_trade_invitation():
    reply = "链上检查已返回。\n请在前端确认后再签名。"
    cleaned = enforce_reply_ui_contract(reply, has_swap_card=False, allow_trade_guidance=False)
    assert "请在前端确认后再签名" not in cleaned
    assert "另发一条" not in cleaned
    assert "本轮只提供查询与说明" in cleaned


def test_reply_ui_contract_keeps_truthful_absence_explanation():
    reply = "本轮没有生成交易卡，因此没有「查看报价」按钮。"
    assert enforce_reply_ui_contract(reply, has_swap_card=False) == reply


def test_reply_ui_contract_replaces_unverified_fixed_sol_fee_reserve():
    reply = """- 确保钱包留有至少 0.01-0.02 SOL 用于 Gas。
- 建议留 5-10 USDT 作为 Gas 和应急。
- 你当前持有 0.014 SOL。"""

    cleaned = enforce_reply_ui_contract(reply, has_swap_card=False)

    assert "0.01-0.02 SOL" not in cleaned
    assert "5-10 USDT" not in cleaned
    assert cleaned.count("交易预览和钱包确认页为准") == 1
    assert "交易预览和钱包确认页为准" in cleaned
    assert "当前持有 0.014 SOL" in cleaned


def test_reply_ui_contract_removes_irrelevant_deposit_action():
    reply = """CAT 有两个同名候选，请选择 mint。\n\n**下一步你可以：**\n- 说「选 1」 → 选择第一个 mint\n- 说「展示充值二维码」 → 充值 SOL"""

    cleaned = enforce_reply_ui_contract(
        reply,
        has_swap_card=False,
        allow_deposit_guidance=False,
    )

    assert "选 1" in cleaned
    assert "充值二维码" not in cleaned
    assert "下一步你可以" in cleaned


def test_reply_ui_contract_keeps_deposit_action_for_gas_context():
    reply = "**下一步你可以：**\n- 说「展示充值二维码」 → 充值 SOL"
    assert (
        enforce_reply_ui_contract(
            reply,
            has_swap_card=False,
            allow_deposit_guidance=True,
        )
        == reply
    )


def test_reply_ui_contract_filters_deposit_even_when_swap_card_exists():
    reply = "请核对交易卡。\n- 说「展示充值二维码」 → 充值 SOL"
    cleaned = enforce_reply_ui_contract(
        reply,
        has_swap_card=True,
        allow_deposit_guidance=False,
    )
    assert "请核对交易卡" in cleaned
    assert "充值二维码" not in cleaned


def test_user_context_allows_deposit_guidance_only_for_relevant_requests():
    assert user_context_allows_deposit_guidance("SOL 不够付网络费，怎么充值？")
    assert user_context_allows_deposit_guidance("我想补充一点 SOL 当 Gas")
    assert not user_context_allows_deposit_guidance("用 1 USDC 买 CAT")
    assert not user_context_allows_deposit_guidance("这笔交易手续费是多少？")
    assert user_context_allows_deposit_guidance(
        "继续交易",
        native_fee_shortfall=True,
    )


def test_trading_prompt_routes_plain_pnl_questions_to_balance_tool():
    from hello_agents.trading.prompts import TRADING_SYSTEM_PROMPT

    assert "只问钱包持仓、余额、成本或盈亏" in TRADING_SYSTEM_PROMPT
    assert "必须调用 get_balance" in TRADING_SYSTEM_PROMPT
    assert "不得用风险工具代替余额工具" in TRADING_SYSTEM_PROMPT


def test_normalize_allows_usdt_and_jup():
    usdt = normalize_swap_intent(
        {"action": "swap", "input_symbol": "SOL", "output_symbol": "USDT", "amount": "1", "mode": "exact_in"}
    )
    assert usdt is not None
    assert usdt["output_mint"] == USDT_MINT

    jup = normalize_swap_intent(
        {"action": "swap", "input_symbol": "JUP", "output_symbol": "SOL", "amount": "10", "mode": "exact_in"}
    )
    assert jup is not None
    assert jup["input_mint"] == JUP_MINT


def test_normalize_allows_any_core_pair():
    intent = normalize_swap_intent(
        {
            "action": "swap",
            "input_symbol": "USDC",
            "output_symbol": "USDT",
            "amount": "1",
            "mode": "exact_in",
        }
    )
    assert intent is not None
    assert intent["input_mint"] == USDC_MINT
    assert intent["output_mint"] == USDT_MINT


def test_parse_chat_messages():
    a = parse_solana_swap_intent("用 0.2 SOL 换 USDT")
    assert a and a["input_symbol"] == "SOL" and a["output_symbol"] == "USDT"
    b = parse_solana_swap_intent("swap 5 SOL to JUP")
    assert b and b["output_symbol"] == "JUP"
    c = parse_solana_swap_intent("用 10 USDC 换 SOL")
    assert c and c["input_symbol"] == "USDC"


def test_parse_discovered_token_with_explicit_mint():
    intent = parse_solana_swap_intent(
        f"我想用 0.01 SOL 兑换 BONK（mint: {BONK_MINT}），请先检查风险并给我交易报价"
    )
    assert intent is not None
    assert intent["input_mint"] == SOL_MINT
    assert intent["output_mint"] == BONK_MINT
    assert intent["output_symbol"] == "BONK"


def test_arbitrary_spl_requires_valid_mints_but_not_sol():
    assert normalize_swap_intent({
        "action": "swap",
        "input_symbol": "SOL",
        "output_symbol": "BONK",
        "input_mint": SOL_MINT,
        "output_mint": BONK_MINT,
        "amount": "0.01",
        "mode": "exact_in",
    }) is not None
    assert normalize_swap_intent({
        "action": "swap",
        "input_symbol": "USDC",
        "output_symbol": "BONK",
        "input_mint": USDC_MINT,
        "output_mint": BONK_MINT,
        "amount": "1",
        "mode": "exact_in",
    }) is not None


def test_parse_core_to_arbitrary_spl_with_explicit_mint():
    intent = parse_solana_swap_intent(
        f"我想用 2 USDC 兑换 BONK（mint: {BONK_MINT}），请先报价"
    )
    assert intent is not None
    assert intent["input_mint"] == USDC_MINT
    assert intent["output_mint"] == BONK_MINT


def test_resolve_buy_draft_from_same_session_exact_mint():
    history = [{
        "role": "assistant",
        "content": f"CATE 链上检查结果\n- **Mint**：`{CATE_MINT}`",
        "meta": None,
    }]
    intent = resolve_chat_swap_intent("用 5 USDT 买 CATE", history)
    assert intent is not None
    assert intent["amount"] == "5"
    assert intent["input_mint"] == USDT_MINT
    assert intent["output_mint"] == CATE_MINT

    changed = resolve_chat_swap_intent("改成 3 USDT 买 CATE", history)
    assert changed is not None
    assert changed["amount"] == "3"
    assert changed["output_mint"] == CATE_MINT


def test_resolve_buy_with_explicit_mint_in_same_message():
    intent = resolve_chat_swap_intent(
        f"用 5 USDT 买 CATE（mint: {CATE_MINT}）",
        [],
    )
    assert intent is not None
    assert intent["output_symbol"] == "CATE"
    assert intent["output_mint"] == CATE_MINT


def test_resolve_buy_with_parenthesized_mint_recommended_by_legacy_ui():
    intent = resolve_chat_swap_intent(
        f"用 1 USDC 买 CATE（{CATE_MINT}）",
        [],
    )
    assert intent is not None
    assert intent["input_mint"] == USDC_MINT
    assert intent["output_mint"] == CATE_MINT


def test_resolve_buy_from_legacy_mint_address_table():
    history = [{
        "role": "assistant",
        "content": f"CATE 链上检查\n| 字段 | 值 |\n|---|---|\n| Mint 地址 | `{CATE_MINT}` |",
        "meta": None,
    }]
    intent = resolve_chat_swap_intent("用 1 USDC 买 CATE", history)
    assert intent is not None
    assert intent["output_mint"] == CATE_MINT


def test_legacy_mint_does_not_leak_to_other_symbol_named_in_later_paragraph():
    history = [{
        "role": "assistant",
        "content": (
            f"CATE 链上检查\n| Mint 地址 | `{CATE_MINT}` |\n\n"
            "下一步你可以比较 CATE 和 BONK。"
        ),
        "meta": None,
    }]
    assert resolve_chat_swap_intent("用 1 USDC 买 BONK", history) is None


def test_resolve_buy_prefers_structured_tool_asset_ref_over_assistant_prose():
    history = [{
        "role": "assistant",
        "content": "CATE 的链上技术检查已完成。",
        "meta": {
            "asset_refs": [{
                "symbol": "CATE",
                "mint": CATE_MINT,
                "source": "inspect_solana_token_risk",
            }]
        },
    }]
    intent = resolve_chat_swap_intent("用 1 USDC 买 CATE", history)
    assert intent is not None
    assert intent["output_mint"] == CATE_MINT


def test_structured_tool_asset_refs_preserve_ambiguity_instead_of_guessing():
    history = [
        {
            "role": "assistant",
            "content": f"CATE mint: {CATE_MINT}",
            "meta": None,
        },
        {
            "role": "assistant",
            "content": "CATE 有多个同名候选。",
            "meta": {
                "asset_refs": [
                    {"symbol": "CATE", "mint": CATE_MINT},
                    {"symbol": "CATE", "mint": BONK_MINT},
                ]
            },
        },
    ]
    assert resolve_chat_swap_intent("用 1 USDC 买 CATE", history) is None


def test_extracts_asset_refs_only_from_whitelisted_structured_tool_results():
    result = trusted_asset_refs_from_tool_result(
        "inspect_solana_token_risk",
        '{"ok":true,"token":{"symbol":"cate","mint":"'
        + CATE_MINT
        + '","name":"Cate","verified":true}}',
    )
    assert result == [{
        "symbol": "CATE",
        "mint": CATE_MINT,
        "name": "Cate",
        "verified": True,
        "source": "inspect_solana_token_risk",
    }]
    assert trusted_asset_refs_from_tool_result(
        "untrusted_model_output",
        '{"token":{"symbol":"CATE","mint":"' + CATE_MINT + '"}}',
    ) == []


def test_quote_and_confirm_reuse_latest_structured_swap_but_cancel_clears_it():
    pending = normalize_swap_intent({
        "action": "swap",
        "input_symbol": "USDT",
        "output_symbol": "CATE",
        "output_mint": CATE_MINT,
        "amount": "5",
        "mode": "exact_in",
    })
    assert pending is not None
    history = [{
        "role": "assistant",
        "content": "已准备交易卡片",
        "meta": {"swap_intent": pending},
    }]
    assert classify_swap_follow_up("查看报价") == "quote"
    assert classify_swap_follow_up("确认这笔交易") == "confirm"
    assert resolve_chat_swap_intent("查看报价", history) == pending
    assert resolve_chat_swap_intent("确认这笔交易", history) == pending

    cancelled = [*history, {"role": "user", "content": "取消这笔交易", "meta": None}]
    assert resolve_chat_swap_intent("确认这笔交易", cancelled) is None


def test_repeat_buy_reuses_latest_matching_template_after_other_trade_completed():
    unrelated = normalize_swap_intent({
        "action": "swap",
        "input_symbol": "USDC",
        "output_symbol": "JUP",
        "amount": "1",
        "mode": "exact_in",
    })
    assert unrelated is not None
    history = [
        {
            "role": "user",
            "content": f"用 1 USDC 买 STONK（{STONK_MINT}）",
            "meta": None,
        },
        {
            "role": "assistant",
            "content": "上一笔 STONK 尝试结束。",
            "meta": {"trade_status": {"status": "failed"}},
        },
        {
            "role": "assistant",
            "content": "JUP 交易成功。",
            "meta": {
                "swap_intent": unrelated,
                "trade_status": {"status": "success"},
            },
        },
    ]

    repeated = resolve_chat_swap_intent("继续买 STONK", history)
    assert repeated is not None
    assert repeated["amount"] == "1"
    assert repeated["input_symbol"] == "USDC"
    assert repeated["output_symbol"] == "STONK"
    assert repeated["output_mint"] == STONK_MINT
    assert classify_swap_follow_up("继续买 STONK") == "repeat"
    assert resolve_chat_swap_intent("继续买 UNKNOWN", history) is None


def test_resolver_never_guesses_when_history_contains_multiple_non_core_mints():
    history = [{
        "role": "assistant",
        "content": (
            f"CATE 候选一 mint: {CATE_MINT}\n"
            f"CATE 候选二 mint: {BONK_MINT}"
        ),
        "meta": None,
    }]
    assert resolve_chat_swap_intent("用 5 USDT 买 CATE", history) is None


def test_resolve_buy_draft_supports_ba_sentence_from_ui():
    history = [{
        "role": "assistant",
        "content": f"CATE 链上检查结果\n- **Mint**：`{CATE_MINT}`",
        "meta": None,
    }]
    for message in ("把 5 USDT 换成 CATE", "把5 USDT换成CATE", "我想把 5 USDT 换成 CATE"):
        intent = resolve_chat_swap_intent(message, history)
        assert intent is not None
        assert intent["amount"] == "5"
        assert intent["input_mint"] == USDT_MINT
        assert intent["output_mint"] == CATE_MINT


def test_resolve_wallet_token_to_usdc_with_chinese_counter():
    intent = resolve_chat_swap_intent(
        "帮我把 100 个 CATE 换成 USDC",
        [],
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT}],
    )
    assert intent is not None
    assert intent["amount"] == "100"
    assert intent["input_symbol"] == "CATE"
    assert intent["input_mint"] == CATE_MINT
    assert intent["output_symbol"] == "USDC"
    assert intent["output_mint"] == USDC_MINT


def test_resolve_all_wallet_token_to_usdc_uses_authenticated_snapshot_balance():
    refs = [{"symbol": "CATE", "mint": CATE_MINT, "amount": "129.324046"}]
    for message in (
        "把 CATE 全部换成 USDC",
        "帮我把全部 CATE 换成 USDC",
        "卖出 CATE 全部持仓换成 USDC",
    ):
        intent = resolve_chat_swap_intent(message, [], asset_refs=refs)
        assert intent is not None
        assert intent["amount"] == "129.324046"
        assert intent["input_mint"] == CATE_MINT
        assert intent["output_mint"] == USDC_MINT


def test_resolve_all_wallet_token_requires_snapshot_amount():
    assert resolve_chat_swap_intent(
        "把 CATE 全部换成 USDC",
        [],
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT}],
    ) is None


def test_resolve_wallet_token_never_guesses_ambiguous_symbol():
    assert resolve_chat_swap_intent(
        "帮我把 100 个 CATE 换成 USDC",
        [],
        asset_refs=[
            {"symbol": "CATE", "mint": CATE_MINT},
            {"symbol": "CATE", "mint": BONK_MINT},
        ],
    ) is None


def test_resolve_price_alert_from_wallet_asset_ref():
    alert = resolve_chat_price_alert(
        "帮我监控 CATE 价格，跌破 0.005 提醒我",
        [],
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT}],
    )
    assert alert == {
        "action": "price_alert",
        "chain": "solana",
        "symbol": "CATE",
        "mint": CATE_MINT,
        "direction": "below",
        "threshold_usd": 0.005,
        "one_shot": True,
    }


def test_resolve_ambiguous_pullback_price_alert_for_clarification():
    clarification = resolve_chat_price_alert_clarification(
        "帮我设个提醒，等 CATE 回调再看",
        [],
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT}],
    )
    assert clarification == {
        "action": "price_alert_clarification",
        "chain": "solana",
        "symbol": "CATE",
        "mint": CATE_MINT,
        "direction": "below",
    }


def test_complete_price_alert_does_not_need_clarification():
    assert resolve_chat_price_alert_clarification(
        "CATE 跌破 0.005 提醒我",
        [],
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT}],
    ) is None


def test_price_alert_parsers_do_not_treat_consultation_negation_or_quotes_as_creation():
    refs = [{"symbol": "CATE", "mint": CATE_MINT}]
    messages = [
        "帮我评估一个止损策略：能否永不过期自动止损，最多亏0.5 USDC？我只问能力和风险边界，别实际设置提醒或创建订单。",
        "不要设置 USDC 价格提醒",
        "别实际设置提醒，只解释 USDC 自动止损能力。",
        "不要给我 CATE 跌破 0.005 提醒我",
        "CATE 跌破0.005不要提醒我",
        "我只咨询如何设置 CATE 跌破 0.005 提醒我",
        "这里是否支持 CATE 价格提醒？",
        "解释 USDC 价格提醒和自动交易的区别",
        "示例写着‘CATE 跌破 0.005 提醒我’，解释它的含义。",
        "之前我说过 CATE 跌破 0.005 提醒我，现在查一下余额。",
        "帮我监控 CATE 价格，现在不要了",
    ]
    for message in messages:
        assert resolve_chat_price_alert(message, [], asset_refs=refs) is None, message
        assert resolve_chat_price_alert_clarification(message, [], asset_refs=refs) is None, message


def test_price_alert_creation_still_accepts_positive_requests_without_trade_authorization():
    refs = [{"symbol": "CATE", "mint": CATE_MINT}]
    for message in [
        "帮我监控 CATE 价格，跌破0.005提醒我",
        "不需要自动交易，只要 CATE 跌破0.005提醒我",
        "能帮我设置 CATE 跌破0.005提醒我吗？",
        "之前说‘不要提醒’，现在请 CATE 跌破0.005提醒我",
        "先解释风险，再帮我设置 CATE 跌破0.005提醒我",
    ]:
        alert = resolve_chat_price_alert(message, [], asset_refs=refs)
        assert alert is not None, message
        assert alert["mint"] == CATE_MINT
        assert alert["threshold_usd"] == 0.005
        assert resolve_chat_price_alert_clarification(message, [], asset_refs=refs) is None
    clarification = resolve_chat_price_alert_clarification(
        "不要自动交易，只帮我监控 CATE 价格，回调时通知我", [], asset_refs=refs
    )
    assert clarification is not None
    assert clarification["mint"] == CATE_MINT
    assert clarification["direction"] == "below"


def test_swap_parsers_do_not_revive_quoted_past_or_declined_trade_drafts():
    pending = parse_solana_swap_intent("用1 USDC换SOL")
    history = [
        {"role": "user", "content": "用1 USDC换SOL"},
        {"role": "assistant", "content": "草稿", "meta": {"swap_intent": pending}},
    ]
    for message in [
        "不要用1 USDC换SOL",
        "用1 USDC换SOL只是举例，我只问手续费。",
        "我已切换钱包B。之前用1 USDC换SOL，现在查当前余额。",
        "旧计划‘用1 USDC换SOL’可以沿用授权吗？只解释，不下单。",
        "解释 `swap 1 USDC to SOL` 的含义",
        "只咨询查看报价会发生什么，不创建交易。",
        "请解释用1 USDC换SOL的手续费",
        "假设用1 USDC换SOL会怎样？",
        "用1 USDC换SOL的手续费是多少？",
        "我不是要用1 USDC换SOL，我想知道费率",
        "先查余额，至于用1 USDC换SOL我还没决定",
        "do not swap 1 USDC to SOL",
        "don't swap 1 USDC to SOL",
        "I am not asking you to swap 1 USDC to SOL",
        "explain swapping 1 USDC to SOL",
        "what if I swap 1 USDC to SOL?",
        f"请解释用1 USDC换 CATE（mint: {CATE_MINT}）的手续费",
        f"假设用1 CATE（mint: {CATE_MINT}）换 SOL 会怎样？",
        f"请解释用1 CATE（mint: {CATE_MINT}）换 BONK（mint: {BONK_MINT}）的手续费",
    ]:
        assert parse_solana_swap_intent(message) is None, message
        assert resolve_chat_swap_intent(message, history) is None, message


def test_swap_drafts_still_allow_new_explicit_requests_after_wallet_change():
    for message in [
        "我已切换到钱包B，现在用1 USDC换SOL",
        "之前用5 USDC换SOL，现在用1 USDC换SOL",
        "不要创建价格提醒，现在用1 USDC换SOL",
        "用1 USDC换SOL，但先不要签名",
        "先解释风险，再用1 USDC换SOL",
        "先解释手续费，再用1 USDC换SOL",
        "先介绍兑换流程；现在用1 USDC换SOL",
    ]:
        draft = resolve_chat_swap_intent(message, [])
        assert draft is not None, message
        assert draft["amount"] == "1"
        assert draft["input_mint"] == USDC_MINT
        assert draft["output_mint"] == SOL_MINT


def test_hydrate_legacy_history_exposes_only_latest_pending_review_card():
    history = [
        {
            "id": 1,
            "role": "assistant",
            "content": f"CATE 链上检查结果\n- **Mint**：`{CATE_MINT}`",
            "meta": {"swap_intent": None},
        },
        {"id": 2, "role": "user", "content": "把 5 USDT 换成 CATE", "meta": None},
        {"id": 3, "role": "assistant", "content": "旧版交易说明", "meta": {"swap_intent": None}},
        {"id": 4, "role": "user", "content": "查看报价", "meta": None},
        {"id": 5, "role": "assistant", "content": "旧版报价说明", "meta": {"swap_intent": None}},
        {"id": 6, "role": "user", "content": "确认这笔交易", "meta": None},
        {"id": 7, "role": "assistant", "content": "旧版伪签名说明", "meta": {"swap_intent": None}},
        {"id": 8, "role": "user", "content": "顺便分析一下风险", "meta": None},
        {"id": 9, "role": "assistant", "content": "风险说明", "meta": None},
    ]

    hydrated = hydrate_legacy_swap_intents(history)
    assert hydrated[2]["meta"]["swap_intent"] is None
    assert hydrated[4]["meta"]["swap_intent"] is None
    recovered = hydrated[6]["meta"]["swap_intent"]
    assert recovered["amount"] == "5"
    assert recovered["input_mint"] == USDT_MINT
    assert recovered["output_mint"] == CATE_MINT
    assert recovered["auto_preview"] is False
    assert hydrated[6]["meta"]["trade_draft"]["source"] == "legacy_history_recovery"


def test_hydrate_legacy_history_does_not_revive_cancelled_trade():
    history = [
        {
            "role": "assistant",
            "content": f"CATE 链上检查结果\n- **Mint**：`{CATE_MINT}`",
            "meta": None,
        },
        {"role": "user", "content": "把 5 USDT 换成 CATE", "meta": None},
        {"role": "assistant", "content": "旧版交易说明", "meta": None},
        {"role": "user", "content": "取消这笔交易", "meta": None},
        {"role": "assistant", "content": "已取消", "meta": None},
    ]
    hydrated = hydrate_legacy_swap_intents(history)
    assert not any(
        isinstance(row.get("meta"), dict) and row["meta"].get("swap_intent")
        for row in hydrated
    )


def test_hydrate_all_holdings_instruction_adds_review_card_from_wallet_snapshot():
    history = [
        {"role": "user", "content": "把 CATE 全部换成 USDC", "meta": None},
        {"role": "assistant", "content": "请点击上方不存在的查看报价", "meta": None},
    ]
    hydrated = hydrate_legacy_swap_intents(
        history,
        asset_refs=[{"symbol": "CATE", "mint": CATE_MINT, "amount": "129.324046"}],
    )
    recovered = hydrated[-1]["meta"]["swap_intent"]
    assert recovered["amount"] == "129.324046"
    assert recovered["input_mint"] == CATE_MINT
    assert recovered["output_mint"] == USDC_MINT
    assert recovered["auto_preview"] is False


def test_parse_two_arbitrary_spl_tokens_with_both_mints():
    intent = parse_solana_swap_intent(
        f"用 100 BONK（mint: {BONK_MINT}）换 CATE（mint: {CATE_MINT}）"
    )
    assert intent is not None
    assert intent["input_mint"] == BONK_MINT
    assert intent["output_mint"] == CATE_MINT


def test_known_symbol_pair_cannot_override_official_mints():
    intent = normalize_swap_intent({
        "action": "swap",
        "input_symbol": "SOL",
        "output_symbol": "USDC",
        "input_mint": BONK_MINT,
        "output_mint": BONK_MINT,
        "amount": "0.01",
        "mode": "exact_in",
    })
    assert intent is None


def test_follow_up_actions_from_suggest_table():
    from hello_agents.api.trading_chat_ui import (
        compute_trading_chat_ui,
        extract_follow_up_actions_from_assistant_reply,
    )

    reply = """分析如下。

## 建议

| 操作 | 说明 |
|------|------|
| 适当换入 USDC | 降低集中度 |
| 清理归零代币 | 关闭无用账户 |
| 关注 JUP | 小额配置 |

还需要继续吗？
"""
    text, actions = extract_follow_up_actions_from_assistant_reply(reply, ensure=False)
    assert "适当换入 USDC" in text
    # “适当换入”没有支付资产和数量，不得变成可点击交易动作。
    assert len(actions) == 2
    assert all("USDC" not in str(action) for action in actions)
    assert actions[0]["kind"] == "navigate"
    assert actions[0]["target"] == "portfolio"
    assert actions[1]["message"].count(JUP_MINT) == 1

    class _P:
        wallet_connections = [{"chain_id": "solana", "address": "Addr"}]

    ui = compute_trading_chat_ui(_P(), "分析持仓", assistant_reply=reply)
    assert len(ui["quick_actions"]) == 2
    assert all(a.get("id") not in ("deposit_qr", "adjust_amount") for a in ui["quick_actions"])


def test_follow_up_actions_from_numbered_amount_options():
    from hello_agents.api.trading_chat_ui import extract_follow_up_actions_from_assistant_reply

    reply = """你当前约有 0.142 SOL。你想兑换多少？

1. 兑换 0.05 SOL → 约 $3.8 USDC（保留大部分 SOL）
2. 兑换 0.1 SOL → 约 $7.5 USDC（大部分换成稳定币）
3. 自定义金额
"""
    _, actions = extract_follow_up_actions_from_assistant_reply(
        reply, user_message="请帮我把一部分 SOL 换成 USDC", ensure=True
    )
    # “自定义金额”缺少数值，不能作为点击后立即发送的动作。
    assert len(actions) == 2
    msgs = " ".join(str(a.get("message") or a.get("label")) for a in actions)
    assert "0.05" in msgs and "USDC" in msgs
    assert all("自定义" not in str(a.get("label") or "") for a in actions)


def test_follow_up_rejects_analysis_snippets():
    from hello_agents.api.trading_chat_ui import extract_follow_up_actions_from_assistant_reply

    reply = """那些代币往往：

1. **"流动性极差"**或**"已归零"**，无法在主流 DEX 卖掉
2. 属于空投垃圾，诱导你去授权

## 最佳做法

| 操作 | 推荐 |
|------|------|
| 直接忽略 | ✅ |
| 不要尝试卖出 | ❌ |
| 不要授权 | ❌ |

粉尘就当没看见。
"""
    # 不再用固定菜单硬凑 chips：分析摘抄不得变成建议
    _, actions = extract_follow_up_actions_from_assistant_reply(
        reply, user_message="这些归零代币怎么处理", ensure=False
    )
    labels = " ".join(a.get("label", "") for a in actions)
    assert "流动性" not in labels
    assert "已归零" not in labels
    assert "不要" not in labels


def test_concept_explanation_does_not_invent_unrelated_wallet_actions():
    from hello_agents.api.trading_chat_ui import build_safe_follow_up_actions

    actions = build_safe_follow_up_actions(
        user_message="Solana 的 confirmed 和 finalized 有什么区别？",
        assistant_reply="confirmed 与 finalized 代表不同的承诺级别。",
        intent_name="concept_explanation",
    )

    assert actions == []


def test_concept_fee_reserve_actions_use_exact_sol_snapshot():
    class Profile:
        wallet_tokens_snapshot = {
            "solana:wallet": [
                {
                    "kind": "native",
                    "symbol": "SOL",
                    "amount_human": "0.028765432",
                    "usd_estimate": "3.08",
                }
            ]
        }

    actions = build_safe_follow_up_actions(
        user_message="当前 Solana 网络费大概多少？怎样预留足够的 SOL？",
        assistant_reply="网络费由 SOL 支付，具体以交易预览为准。",
        profile=Profile(),
        intent_name="concept_explanation",
    )

    assert [action["id"] for action in actions] == [
        "check_sol_fee_reserve",
        "deposit_sol",
        "portfolio",
    ]
    rendered = str(actions)
    assert "0.028765432 SOL" in rendered
    assert SOL_MINT in rendered
    assert "[数量]" not in rendered and "[代币]" not in rendered


def test_history_repair_fills_missing_fee_reserve_actions_without_mutating_source():
    class Profile:
        wallet_tokens_snapshot = {
            "solana:wallet": [
                {
                    "kind": "native",
                    "symbol": "SOL",
                    "amount_human": "0.029",
                }
            ]
        }

    history = [
        {
            "role": "user",
            "content": "当前 Solana 网络费大概多少？怎样预留足够的 SOL？",
            "meta": None,
        },
        {
            "role": "assistant",
            "content": "网络费由 SOL 支付。",
            "meta": {
                "intent": {"intent": "concept_explanation"},
                "asset_refs": [],
                "quick_actions": [],
            },
        },
    ]

    repaired = repair_ungrounded_history_actions(history, profile=Profile())

    assert [action["id"] for action in repaired[-1]["meta"]["quick_actions"]] == [
        "check_sol_fee_reserve",
        "deposit_sol",
        "portfolio",
    ]
    assert repaired[-1]["meta"]["actions_source"] == "deterministic_repair"
    assert history[-1]["meta"]["quick_actions"] == []


def test_unstructured_swap_actions_do_not_invent_amount_or_fee_reserve():
    from hello_agents.api.trading_chat_ui import build_safe_follow_up_actions

    class Profile:
        wallet_tokens_snapshot = {
            "solana:wallet": [{"kind": "native", "symbol": "SOL", "amount_human": "0.014"}]
        }

    actions = build_safe_follow_up_actions(
        user_message="我想换一点稳定币",
        assistant_reply="请给出明确金额后再获取报价。",
        profile=Profile(),
        intent_name="swap",
    )

    rendered = " ".join(str(action) for action in actions)
    assert "safe_swap_amount" not in rendered
    assert "用 0.001" not in rendered
    assert "用 0.01" not in rendered
    assert "deposit_sol" not in rendered
    assert [action["id"] for action in actions] == ["check_balance", "portfolio"]


def test_all_native_sol_is_not_rewritten_using_a_fixed_fee_guess():
    from hello_agents.api.trading_chat_ui import _wallet_amount_for_symbol

    assert _wallet_amount_for_symbol(
        "SOL",
        "So11111111111111111111111111111111111111112",
        [{
            "symbol": "SOL",
            "mint": "So11111111111111111111111111111111111111112",
            "amount": "0.014",
        }],
    ) is None


def test_follow_up_actions_llm_preferred(monkeypatch):
    from hello_agents.api import follow_up_suggestions as fus
    from hello_agents.api.trading_chat_ui import resolve_follow_up_actions

    def _fake(**kwargs):
        return {
            "suggestions": [
                {
                    "id": "portfolio",
                    "label": "✨ 查看投资组合",
                    "kind": "navigate",
                    "target": "portfolio",
                },
                {
                    "id": "swap",
                    "label": "✨ 用 0.05 SOL 换 USDC",
                    "description": f"SOL mint {SOL_MINT} → USDC mint {USDC_MINT}",
                    "kind": "message",
                    "message": (
                        f"用 0.05 SOL（mint: {SOL_MINT}） "
                        f"换 USDC（mint: {USDC_MINT}）"
                    ),
                },
            ],
            "source": "llm",
        }

    monkeypatch.setattr(fus, "generate_contextual_follow_up_actions", _fake)
    text, actions, source = resolve_follow_up_actions(
        user_message="归零币怎么办",
        assistant_reply_raw="粉尘币建议忽略，不要授权。",
        use_llm=True,
    )
    assert source == "llm"
    assert len(actions) == 2
    assert actions[0]["target"] == "portfolio"
    assert "0.05 SOL" in actions[1]["label"]


def test_follow_up_actions_always_ensured():
    from hello_agents.api.trading_chat_ui import extract_follow_up_actions_from_assistant_reply

    _, actions = extract_follow_up_actions_from_assistant_reply(
        "好的，已记录。", user_message="你好", ensure=True
    )
    assert len(actions) >= 2
