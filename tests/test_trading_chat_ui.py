"""任意精确 mint swap intent 与聊天正则解析。"""

from hello_agents.api.trading_chat_ui import (
    classify_swap_follow_up,
    hydrate_legacy_swap_intents,
    parse_solana_swap_intent,
    resolve_chat_swap_intent,
    resolve_chat_price_alert,
    resolve_chat_price_alert_clarification,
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
    assert len(actions) == 3
    assert actions[0]["kind"] == "message"
    assert "USDC" in actions[0]["label"]

    class _P:
        wallet_connections = [{"chain_id": "solana", "address": "Addr"}]

    ui = compute_trading_chat_ui(_P(), "分析持仓", assistant_reply=reply)
    assert len(ui["quick_actions"]) == 3
    assert all(a.get("id") not in ("deposit_qr", "adjust_amount", "portfolio") for a in ui["quick_actions"])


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
    assert len(actions) >= 3
    msgs = " ".join(str(a.get("message") or a.get("label")) for a in actions)
    assert "0.05" in msgs and "USDC" in msgs
    assert any("自定义" in str(a.get("label") or "") for a in actions)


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


def test_follow_up_actions_llm_preferred(monkeypatch):
    from hello_agents.api import follow_up_suggestions as fus
    from hello_agents.api.trading_chat_ui import resolve_follow_up_actions

    def _fake(**kwargs):
        return {
            "suggestions": [
                {
                    "id": "core",
                    "label": "✨ 查看核心资产",
                    "kind": "message",
                    "message": "请只列出我有价值的核心持仓",
                },
                {
                    "id": "swap",
                    "label": "✨ 换一点 USDC",
                    "kind": "message",
                    "message": "用 0.05 SOL 换 USDC",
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
    assert "核心资产" in actions[0]["label"]


def test_follow_up_actions_always_ensured():
    from hello_agents.api.trading_chat_ui import extract_follow_up_actions_from_assistant_reply

    _, actions = extract_follow_up_actions_from_assistant_reply(
        "好的，已记录。", user_message="你好", ensure=True
    )
    assert len(actions) >= 2
