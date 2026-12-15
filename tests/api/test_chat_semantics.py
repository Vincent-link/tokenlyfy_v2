"""Flash semantics may select intent; deterministic bindings constrain its effects."""

import json
from types import SimpleNamespace

import pytest

from hello_agents.api.chat_semantics import resolve_semantic_controls, structured_chat_ui, swap_clarification_ui
from hello_agents.trading.schemas import MINT_BY_SYMBOL, build_swap_intent


SOL = MINT_BY_SYMBOL["SOL"]
USDC = MINT_BY_SYMBOL["USDC"]
TOKEN_A = "A" * 44
TOKEN_B = "B" * 44


def resolve(semantics, *, message="", history=None, wallet=None, selected=None):
    return resolve_semantic_controls(
        semantics,
        user_message=message,
        history=history or [],
        wallet_assets=wallet or [],
        selected_assets=selected,
    )


def swap_semantics(**changes):
    return {
        "request_mode": "action",
        "swap": {
            "input_symbol": "USDC", "output_symbol": "SOL", "amount": "1.00000001",
            **changes,
        },
    }


def draft_row(*, output_symbol="SOL", output_mint=SOL, amount="1.00000001", **meta):
    return {
        "role": "assistant",
        "meta": {
            "swap_intent": build_swap_intent(
                "USDC", output_symbol, amount, input_mint=USDC, output_mint=output_mint,
            ),
            **meta,
        },
    }


def identity_row(*mints, source="inspect_solana_token_risk"):
    return {"role": "assistant", "meta": {"asset_refs": [
        {"symbol": "CATE", "mint": mint, "source": source} for mint in mints
    ]}}


def partial_row(partial):
    return {"role": "assistant", "meta": {"swap_clarification": partial,
                                            "trade_draft": {"state": "collecting"}}}


@pytest.mark.parametrize("follow_up_control", ["clarify", "quote", "confirm"])
def test_sell_all_then_output_keeps_parameters_until_complete(follow_up_control):
    wallet = [{"symbol": "JUP", "mint": MINT_BY_SYMBOL["JUP"], "amount": "31.444585"}]
    initial = resolve({"request_mode": "action", "swap": {"input_symbol": "JUP"}}, wallet=wallet)
    assert initial["swap_intent"] is None
    partial = initial["swap_clarification"]
    assert partial["amount"] is None
    assert set(partial["missing"]) == {"amount", "output_asset"}
    first_text, first_actions = swap_clarification_ui(partial)
    assert "多少 JUP" in first_text
    assert [action["message"] for action in first_actions] == [
        "卖出 25%", "卖出 50%", "全部", "换成 USDC", "换成 USDT", "换成 SOL",
    ]
    history = [partial_row(partial)]
    second = resolve({"request_mode": "action", "swap_control": follow_up_control,
                      "swap": {"amount": "__ALL__"}}, history=history, wallet=wallet)
    assert second["swap_intent"] is None
    partial = second["swap_clarification"]
    assert partial["missing"] == ["output_asset"]
    text, actions = swap_clarification_ui(partial)
    assert "31.444585 JUP" in text
    assert "多少" not in text
    assert [a["message"] for a in actions] == ["换成 USDC", "换成 USDT", "换成 SOL"]
    history.append(partial_row(partial))
    # Resolve ALL only against the current snapshot, never the earlier amount.
    wallet[0]["amount"] = "30.5"
    completed = resolve({"request_mode": "action", "swap_control": "clarify",
                         "swap": {"output_symbol": "USDC"}}, history=history, wallet=wallet)
    assert completed["swap_intent"] == build_swap_intent("JUP", "USDC", "30.5")
    assert completed["swap_clarification"] is None


def test_partial_draft_supports_target_before_quantity_and_asset_change():
    pending = resolve({"request_mode": "action", "swap": {"input_symbol": "JUP"}})["swap_clarification"]
    target = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "USDC"}},
                     history=[partial_row(pending)])
    assert target["swap_clarification"]["missing"] == ["amount"]
    assert [a["label"] for a in swap_clarification_ui(target["swap_clarification"])[1]] == [
        "卖出 25%", "卖出 50%", "卖出全部",
    ]
    complete = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"amount": "10"}},
                       history=[partial_row(target["swap_clarification"])])
    assert complete["swap_intent"] == build_swap_intent("JUP", "USDC", "10")
    pending["amount"] = "__ALL__"
    changed = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"input_symbol": "SOL"}},
                      history=[partial_row(pending)])
    assert changed["swap_clarification"]["input_mint"] == SOL
    assert changed["swap_clarification"]["amount"] is None


@pytest.mark.parametrize("percent,expected", [("25", "7.861146"), ("50", "15.722292"), ("100", "31.444585")])
def test_percentage_rounds_down_to_mint_precision_and_rechecks_balance_on_next_turn(percent, expected):
    wallet = [{"symbol": "JUP", "mint": MINT_BY_SYMBOL["JUP"], "amount": "31.444585", "decimals": "6"}]
    result = resolve({"request_mode": "action", "swap": {"input_symbol": "JUP", "amount_percent": percent}}, wallet=wallet)
    partial = result["swap_clarification"]
    assert partial["amount"] is None
    assert partial["amount_percent"] == percent
    assert partial["resolved_amount"] == expected
    assert partial["missing"] == ["output_asset"]
    text, actions = swap_clarification_ui(partial)
    assert f"{percent}%" in text and expected in text
    assert [a["message"] for a in actions] == ["换成 USDC", "换成 USDT", "换成 SOL"]
    wallet[0]["amount"] = "20"
    completed = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "USDC"}},
                        history=[partial_row(partial)], wallet=wallet)
    assert completed["swap_intent"] == build_swap_intent("JUP", "USDC", str(int(percent) // 5))


@pytest.mark.parametrize("percent", ["0", "-1", "100.01", "NaN", "Infinity", "25%", "", True, 25])
def test_invalid_percentage_does_not_authorize_a_quantity(percent):
    result = resolve(swap_semantics(amount=None, amount_percent=percent))
    assert result["swap_intent"] is None
    assert "amount" in result["swap_clarification"]["missing"]


@pytest.mark.parametrize("decimals", [None, "unknown", "6.0", -1, 256, True])
def test_percentage_requires_verified_precision(decimals):
    result = resolve(swap_semantics(amount=None, amount_percent="25"),
                     wallet=[{"symbol": "USDC", "mint": USDC, "amount": "3", "decimals": decimals}])
    assert result["swap_intent"] is None
    assert result["swap_clarification"]["missing"] == ["balance"]
    assert swap_clarification_ui(result["swap_clarification"])[1][0]["label"] == "重新核对可用余额"


def test_percentage_does_not_round_up_dust_or_treat_percentage_as_token_quantity():
    wallet = [{"symbol": "USDC", "mint": USDC, "amount": "0.000001", "decimals": 6}]
    result = resolve(swap_semantics(amount=None, amount_percent="25"), wallet=wallet)
    assert result["swap_intent"] is None
    assert "最小交易单位" in swap_clarification_ui(result["swap_clarification"])[0]
    conflict = resolve(swap_semantics(amount="25", amount_percent="25"), wallet=wallet)
    assert conflict["swap_intent"] is None
    assert conflict["swap_clarification"]["amount"] is None


def test_percentage_quantity_replacement_and_input_change_clear_previous_authorization():
    wallet = [{"symbol": "JUP", "mint": MINT_BY_SYMBOL["JUP"], "amount": "20", "decimals": 6}]
    pending = {"input_symbol": "JUP", "input_mint": MINT_BY_SYMBOL["JUP"], "amount": "__ALL__"}
    percent = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"amount_percent": "50"}},
                      history=[partial_row(pending)], wallet=wallet)["swap_clarification"]
    assert percent["amount"] is None and percent["resolved_amount"] == "10"
    exact = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"amount": "3"}},
                    history=[partial_row(percent)], wallet=wallet)["swap_clarification"]
    assert exact["amount"] == "3" and exact["amount_percent"] is None
    changed = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"input_symbol": "SOL"}},
                      history=[partial_row(percent)], wallet=wallet)["swap_clarification"]
    assert changed["amount"] is None and changed["amount_percent"] is None


def test_output_options_do_not_offer_the_input_token():
    partial = resolve({"request_mode": "action", "swap": {"input_symbol": "USDC"}})["swap_clarification"]
    actions = swap_clarification_ui(partial)[1]
    assert len(actions) == 5
    assert not any(action["message"] == "换成 USDC" for action in actions)


@pytest.mark.parametrize("update,expected", [
    ({"amount": "5"}, {"amount": "5", "output_symbol": "SOL"}),
    ({"output_symbol": "JUP"}, {"amount": "10", "output_symbol": "JUP"}),
])
def test_explicit_modify_merges_only_current_changes_into_complete_draft(update, expected):
    result = resolve({"request_mode": "action", "swap_control": "modify", "swap": update},
                     history=[draft_row(amount="10")])
    assert result["swap_control"] == "modify"
    assert result["swap_intent"]["input_symbol"] == "USDC"
    for field, value in expected.items():
        assert result["swap_intent"][field] == value


@pytest.mark.parametrize("barrier", [
    {"trade_draft": {"state": "cancelled"}}, {"trade_draft": {"state": "submitted"}},
    {"trade_status": {"status": "pending"}}, {"trade_status": {"status": "success"}},
    {"trade_status": {"status": "failed"}}, {"trade_status": {"status": "unknown"}},
    {"intent": {"intent": "balance_query"}},
])
def test_modify_does_not_cross_closed_submitted_or_unrelated_turn(barrier):
    result = resolve({"request_mode": "action", "swap_control": "modify", "swap": {"amount": "5"}},
                     history=[draft_row(), {"role": "assistant", "meta": barrier}])
    assert result["swap_intent"] is None
    assert result["swap_clarification"] is None


def test_modify_input_resets_quantity_and_new_request_never_borrows_old_fields():
    result = resolve({"request_mode": "action", "swap_control": "modify", "swap": {"input_symbol": "JUP"}},
                     history=[draft_row(amount="10")])
    assert result["swap_clarification"]["amount"] is None
    assert result["swap_clarification"]["output_symbol"] == "SOL"
    new = resolve({"request_mode": "action", "swap_control": "quote", "swap": {"input_symbol": "JUP"}},
                  history=[draft_row(amount="10")])
    assert new["swap_clarification"]["amount"] is None
    assert new["swap_clarification"]["output_symbol"] is None


@pytest.mark.parametrize("mint,symbol,refs", [
    (SOL, "SOL", []), (TOKEN_A, "CATE", [{"symbol": "CATE", "mint": TOKEN_A}]),
])
def test_mint_only_uses_exact_trusted_identity(mint, symbol, refs):
    result = resolve(swap_semantics(output_symbol=None, output_mint=mint), message=mint, wallet=refs)
    assert result["swap_intent"]["output_symbol"] == symbol
    assert result["swap_intent"]["output_mint"] == mint


def test_unknown_explicit_mint_is_preserved_until_metadata_can_be_loaded():
    first = resolve(swap_semantics(output_symbol=None, output_mint=TOKEN_A), message=TOKEN_A)
    partial = first["swap_clarification"]
    assert partial["output_mint"] == TOKEN_A
    text, actions = swap_clarification_ui(partial)
    assert "已保留接收资产的 mint" in text
    assert all(action.get("message") != "换成 USDC" for action in actions)
    resumed = resolve_semantic_controls(
        {"request_mode": "action", "swap_control": "quote"}, user_message="重新报价",
        history=[partial_row(partial)], wallet_assets=[],
        trusted_assets=[{"symbol": "CATE", "mint": TOKEN_A}],
    )
    assert resumed["swap_intent"]["output_mint"] == TOKEN_A
    assert resumed["swap_intent"]["output_symbol"] == "CATE"
    invented = resolve(swap_semantics(output_symbol=None, output_mint=TOKEN_A))
    assert invented["swap_clarification"]["output_mint"] is None


def test_mint_only_modification_does_not_reuse_previous_display_symbol():
    changed = resolve({"request_mode": "action", "swap_control": "modify", "swap": {"output_mint": TOKEN_A}},
                      message=TOKEN_A, history=[draft_row()], wallet=[{"symbol": "CATE", "mint": TOKEN_A}])
    assert changed["swap_intent"]["output_symbol"] == "CATE"
    assert changed["swap_intent"]["output_mint"] == TOKEN_A


def test_modify_same_symbol_selection_replaces_saved_binding():
    row = draft_row(output_symbol="CATE", output_mint=TOKEN_A, amount="10")
    result = resolve({"request_mode": "action", "swap_control": "modify", "swap": {"output_symbol": "CATE"}},
                     history=[row], selected=[{"chain": "solana", "symbol": "CATE", "mint": TOKEN_B}])
    assert result["swap_intent"]["output_mint"] == TOKEN_B
    assert result["swap_intent"]["amount"] == "10"


@pytest.mark.parametrize("barrier", [
    {"trade_draft": {"state": "cancelled"}},
    {"trade_status": {"status": "pending"}},
    {"trade_status": {"status": "success"}},
    {"intent": {"intent": "balance_query"}},
])
def test_clarification_cannot_cross_cancel_submission_or_another_topic(barrier):
    pending = partial_row({"input_symbol": "JUP", "amount": "__ALL__"})
    update = {"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "USDC"}}
    result = resolve(update, history=[pending, {"role": "assistant", "meta": barrier}])
    assert result["swap_intent"] is None
    assert result["swap_clarification"] is None
    assert resolve(update, history=[])["swap_intent"] is None


def test_incomplete_new_request_does_not_restore_an_older_complete_trade():
    partial = resolve({"request_mode": "action", "swap": {"input_symbol": "JUP"}})["swap_clarification"]
    result = resolve({"request_mode": "action", "swap_control": "quote"},
                     history=[draft_row(amount="99"), partial_row(partial)])
    assert result["swap_intent"] is None
    assert result["swap_clarification"]["input_symbol"] == "JUP"


def test_legacy_incomplete_semantics_recover_without_parsing_assistant_text():
    row = {"role": "assistant", "content": "当前会话里没有可恢复的待确认交易。",
           "meta": {"intent": {"semantics": {"request_mode": "action", "swap_control": "quote",
                                              "swap": {"input_symbol": "JUP", "amount": "__ALL__"}}}}}
    result = resolve({"request_mode": "action", "swap_control": "clarify",
                      "swap": {"output_symbol": "USDC", "amount": "__ALL__"}},
                     history=[row], wallet=[{"symbol": "JUP", "mint": MINT_BY_SYMBOL["JUP"], "amount": "31.444585"}])
    assert result["swap_intent"] == build_swap_intent("JUP", "USDC", "31.444585")
    unconfirmed = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "USDC"}},
                          history=[row], wallet=[{"symbol": "JUP", "mint": MINT_BY_SYMBOL["JUP"], "amount": "31.444585"}])
    assert unconfirmed["swap_intent"] is None
    assert "amount" in unconfirmed["swap_clarification"]["missing"]


def test_partial_noncore_identity_remains_bound_across_turns():
    pending = resolve(swap_semantics(input_symbol="CATE", input_mint=TOKEN_A, output_symbol=None, amount=None),
                      message=f"卖出 CATE，mint {TOKEN_A}")["swap_clarification"]
    result = resolve({"request_mode": "action", "swap_control": "clarify",
                      "swap": {"output_symbol": "USDC", "amount": "2"}}, history=[partial_row(pending)])
    assert result["swap_intent"]["input_mint"] == TOKEN_A
    bad = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"input_mint": TOKEN_B}},
                  history=[partial_row(pending)])
    assert bad["swap_intent"] is None
    assert bad["swap_clarification"]["input_mint"] is None


def test_action_binds_exact_core_mints_and_preserves_decimal_amount():
    result = resolve(swap_semantics(), message="请准备这笔兑换")
    assert result["swap_intent"] == build_swap_intent("USDC", "SOL", "1.00000001")
    assert result["swap_control"] is None
    assert result["price_alert"] is None


@pytest.mark.parametrize("amount", [
    "NaN", "sNaN", "Inf", "Infinity", "-Infinity", "-1", "0", "1e30", "1e309",
    "", "not-a-number", None, 1, True,
])
def test_invalid_or_nonfinite_amount_never_builds_swap(amount):
    assert resolve(swap_semantics(amount=amount))["swap_intent"] is None


@pytest.mark.parametrize("amount", ["1_0", "١٠"])
def test_nonstandard_decimal_notation_is_rejected_or_canonicalized_for_the_client(amount):
    intent = resolve(swap_semantics(amount=amount))["swap_intent"]
    assert intent is None or intent["amount"] == "10"


@pytest.mark.parametrize("mode", ["consultation", "explanation", "none", None])
def test_non_action_mode_blocks_all_swap_and_alert_controls(mode):
    semantics = {
        **swap_semantics(), "request_mode": mode, "swap_control": "confirm",
        "price_alert": {"symbol": "SOL", "direction": "below", "threshold_usd": "100"},
    }
    assert all(value is None for value in resolve(semantics, history=[draft_row()]).values())


def test_core_symbol_cannot_be_bound_to_another_contract():
    assert resolve(swap_semantics(output_mint=TOKEN_A), message=TOKEN_A)["swap_intent"] is None
    assert resolve(swap_semantics(output_symbol="USDC"))["swap_intent"] is None


def test_noncore_mint_cannot_come_only_from_the_model():
    semantics = swap_semantics(output_symbol="CATE", output_mint=TOKEN_A)
    assert resolve(semantics, message="用 1 USDC 买 CATE")["swap_intent"] is None
    result = resolve(semantics, message=f"用 1 USDC 买 CATE（mint: {TOKEN_A}）")
    assert result["swap_intent"]["output_mint"] == TOKEN_A


def test_noncore_identity_can_come_from_trusted_history_or_current_wallet():
    semantics = swap_semantics(output_symbol="CATE")
    trusted = resolve(semantics, history=[identity_row(TOKEN_A)])
    assert trusted["swap_intent"]["output_mint"] == TOKEN_A
    wallet = resolve(semantics, wallet=[{"symbol": "CATE", "mint": TOKEN_A, "amount": "2"}])
    assert wallet["swap_intent"]["output_mint"] == TOKEN_A
    assert resolve(semantics, history=[identity_row(TOKEN_A, source="model_text")])["swap_intent"] is None
    assert resolve(semantics, history=[{"role": "assistant", "content": f"CATE mint: {TOKEN_A}"}])["swap_intent"] is None


@pytest.mark.parametrize("model_mint", [None, TOKEN_A, TOKEN_B])
def test_same_symbol_conflict_requires_user_to_choose_exact_mint(model_mint):
    result = resolve(
        swap_semantics(output_symbol="CATE", output_mint=model_mint),
        message="用 1 USDC 买 CATE", history=[identity_row(TOKEN_A, TOKEN_B)],
    )
    assert result["swap_intent"] is None


def test_same_symbol_conflict_accepts_the_explicit_user_selected_mint():
    result = resolve(
        swap_semantics(output_symbol="CATE", output_mint=TOKEN_B),
        message=f"用 1 USDC 买 CATE（mint: {TOKEN_B}）", history=[identity_row(TOKEN_A, TOKEN_B)],
    )
    assert result["swap_intent"]["output_mint"] == TOKEN_B


def test_all_uses_current_wallet_amount_instead_of_prior_snapshot_or_swap():
    old = identity_row(TOKEN_A)
    old["meta"]["asset_refs"][0]["amount"] = "999"
    history = [old, draft_row(output_symbol="CATE", output_mint=TOKEN_A, amount="888")]
    semantics = swap_semantics(input_symbol="CATE", input_mint=TOKEN_A, output_symbol="SOL", amount="__ALL__")
    result = resolve(semantics, history=history, wallet=[{"symbol": "CATE", "mint": TOKEN_A, "amount": "2.000000007"}])
    assert result["swap_intent"]["amount"] == "2.000000007"
    assert resolve(semantics, history=history)["swap_intent"] is None


@pytest.mark.parametrize("wallet", [
    [{"symbol": "CATE", "mint": TOKEN_A, "amount": "0"}],
    [{"symbol": "CATE", "mint": TOKEN_A, "amount": "NaN"}],
    [{"symbol": "CATE", "mint": TOKEN_B, "amount": "100"}],
    [{"symbol": "CATE", "mint": TOKEN_A, "amount": "2"}, {"symbol": "CATE", "mint": TOKEN_A, "amount": "3"}],
])
def test_all_rejects_missing_invalid_or_ambiguous_current_balance(wallet):
    semantics = swap_semantics(input_symbol="CATE", input_mint=TOKEN_A, amount="__ALL__")
    assert resolve(semantics, message=TOKEN_A, wallet=wallet)["swap_intent"] is None


@pytest.mark.parametrize("control", ["quote", "confirm"])
def test_trade_controls_restore_only_structured_assistant_metadata(control):
    semantics = {"request_mode": "action", "swap_control": control}
    stored = draft_row(amount="2.125")
    stored["meta"] = json.dumps(stored["meta"])
    result = resolve(semantics, history=[stored])
    assert result["swap_intent"]["amount"] == "2.125"
    assert result["swap_control"] == control
    for history in [[], [{"role": "user", "content": "用 2.125 USDC 换 SOL"}], [{**draft_row(), "role": "user"}]]:
        assert resolve(semantics, history=history)["swap_intent"] is None


@pytest.mark.parametrize("history", [[], [draft_row(amount="99")], [partial_row({"input_symbol": "JUP"})],
                                     [draft_row(trade_draft={"state": "cancelled"})]])
def test_complete_new_quote_uses_current_parameters_even_without_an_old_draft(history):
    semantics = {**swap_semantics(input_symbol="SOL", output_symbol="PUMP", output_mint=TOKEN_A, amount="0.01"),
                 "swap_control": "quote"}
    result = resolve(semantics, message=f"用 0.01 SOL 兑换 PUMP，mint: {TOKEN_A}，给报价", history=history)
    assert result["swap_intent"]["amount"] == "0.01"
    assert result["swap_intent"]["input_mint"] == SOL
    assert result["swap_intent"]["output_mint"] == TOKEN_A


@pytest.mark.parametrize("changes", [{"amount": None}, {"output_symbol": "UNKNOWN", "output_mint": None},
                                    {"amount": "NaN"}, {"output_symbol": "CATE", "output_mint": TOKEN_B}])
def test_invalid_or_incomplete_new_quote_never_falls_back_to_an_old_trade(changes):
    result = resolve({**swap_semantics(**changes), "swap_control": "quote"}, history=[draft_row(amount="99")])
    assert result["swap_intent"] is None
    assert result["swap_clarification"] is not None


def test_confirm_control_cannot_replace_a_stored_trade_with_model_parameters():
    result = resolve({**swap_semantics(amount="999"), "swap_control": "confirm"}, history=[draft_row(amount="2")])
    assert result["swap_intent"]["amount"] == "2"


def test_selected_identity_binds_without_an_address_in_prose_and_survives_history():
    asset = {"chain": "solana", "symbol": "CATE", "mint": TOKEN_B}
    semantics = {**swap_semantics(output_symbol="CATE"), "swap_control": "quote"}
    result = resolve(semantics, message="用 1 USDC 买 CATE，给报价", selected=[asset])
    assert result["swap_intent"]["output_mint"] == TOKEN_B
    stored = {"role": "user", "meta": {"selected_assets": [asset]}}
    assert resolve(semantics, history=[stored])["swap_intent"]["output_mint"] == TOKEN_B
    assert resolve({**semantics, "request_mode": "consultation"}, selected=[asset])["swap_intent"] is None


def test_ambiguous_assets_offer_exact_choices_and_selection_completes_pending_quote():
    semantics = {**swap_semantics(output_symbol="CATE"), "swap_control": "quote"}
    history = [identity_row(TOKEN_A, TOKEN_B)]
    result = resolve(semantics, history=history)
    assert result["swap_intent"] is None
    partial = result["swap_clarification"]
    _, actions = swap_clarification_ui(partial)
    assert len(actions) == 2
    assert all(TOKEN_A not in action["message"] and TOKEN_B not in action["message"] for action in actions)
    chosen = actions[1]["selected_assets"]
    completed = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "CATE"}},
                        selected=chosen, history=history + [partial_row(partial)])
    assert completed["swap_intent"]["output_mint"] == TOKEN_B
    assert completed["swap_intent"]["amount"] == "1.00000001"
    # The model cannot swap the explicitly selected token for the other candidate.
    assert resolve(swap_semantics(output_symbol="CATE", output_mint=TOKEN_A),
                   selected=chosen, history=history)["swap_intent"] is None


def test_selected_same_symbol_asset_stays_bound_while_asking_amount_and_output():
    selected = [{"chain": "solana", "symbol": "CATE", "mint": TOKEN_B}]
    history = [identity_row(TOKEN_A, TOKEN_B)]
    first = resolve({"request_mode": "action", "swap": {"input_symbol": "CATE"}}, selected=selected, history=history)
    partial = first["swap_clarification"]
    assert partial["input_mint"] == TOKEN_B
    second = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"amount": "3"}},
                     history=history + [partial_row(partial)])
    partial = second["swap_clarification"]
    assert partial["input_mint"] == TOKEN_B
    third = resolve({"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "SOL"}},
                    history=history + [partial_row(partial)])
    assert third["swap_intent"]["input_mint"] == TOKEN_B
    assert third["swap_intent"]["amount"] == "3"


@pytest.mark.parametrize("control", ["quote", "confirm"])
@pytest.mark.parametrize("barrier", [
    {"trade_status": {"status": "pending"}},
    {"trade_status": {"status": "success"}},
    {"trade_draft": {"state": "cancelled"}},
])
def test_terminal_or_pending_state_does_not_revive_an_older_draft(control, barrier):
    history = [draft_row(), {"role": "assistant", "meta": barrier}]
    assert resolve({"request_mode": "action", "swap_control": control}, history=history)["swap_intent"] is None


def test_cancel_never_creates_a_replacement_draft():
    result = resolve({**swap_semantics(), "swap_control": "cancel"}, history=[draft_row()])
    assert result["swap_control"] == "cancel"
    assert result["swap_intent"] is None


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-1"])
def test_restore_rejects_nonfinite_or_negative_stored_amount(amount):
    result = resolve({"request_mode": "action", "swap_control": "quote"}, history=[draft_row(amount=amount)])
    assert result["swap_intent"] is None


def test_repeat_binds_exact_target_instead_of_latest_unrelated_trade():
    target = draft_row(output_symbol="CATE", output_mint=TOKEN_A, amount="4.75", trade_status={"status": "success"})
    history = [target, draft_row(amount="999")]
    semantics = {"request_mode": "action", "swap_control": "repeat", "focus_symbols": ["CATE"], "focus_mints": [TOKEN_A]}
    result = resolve(semantics, message=f"继续买 CATE（mint: {TOKEN_A}）", history=history)
    assert result["swap_intent"]["output_mint"] == TOKEN_A
    assert result["swap_intent"]["amount"] == "4.75"
    assert resolve({**semantics, "focus_mints": [TOKEN_B]}, message=TOKEN_B, history=history)["swap_intent"] is None
    assert resolve({**semantics, "focus_symbols": []}, history=history)["swap_intent"] is None
    assert resolve({**semantics, "focus_symbols": ["CATE", "SOL"]}, history=history)["swap_intent"] is None
    history.append({"role": "assistant", "meta": {"trade_status": {"status": "pending"}}})
    assert resolve(semantics, history=history)["swap_intent"] is None


def test_price_alert_builds_a_draft_only_from_complete_action_fields():
    semantics = {"request_mode": "action", "price_alert": {"symbol": "SOL", "direction": "below", "threshold_usd": "99.125"}}
    result = resolve(semantics)
    assert result["price_alert"] == {
        "action": "price_alert", "chain": "solana", "symbol": "SOL", "mint": SOL,
        "direction": "below", "threshold_usd": 99.125, "one_shot": True,
    }
    assert result["price_alert_clarification"] is None
    assert resolve({**semantics, "request_mode": "consultation"})["price_alert"] is None


@pytest.mark.parametrize("direction,threshold", [(None, "100"), ("above", None), ("below", "NaN"), ("above", "Infinity"), ("below", "-1")])
def test_price_alert_missing_or_invalid_parameters_require_clarification(direction, threshold):
    result = resolve({"request_mode": "action", "price_alert": {"symbol": "SOL", "direction": direction, "threshold_usd": threshold}})
    assert result["price_alert"] is None
    assert result["price_alert_clarification"] == {
        "action": "price_alert_clarification", "chain": "solana", "symbol": "SOL", "mint": SOL,
        "direction": direction,
    }


def test_price_alert_does_not_build_zero_threshold_after_float_underflow():
    result = resolve({"request_mode": "action", "price_alert": {"symbol": "SOL", "direction": "below", "threshold_usd": "1e-400"}})
    assert result["price_alert"] is None


@pytest.mark.parametrize("mode,flag,expected", [
    ("action", True, True), ("consultation", True, False), (None, True, False),
    ("action", False, False), ("action", "true", False), ("action", 1, False),
])
def test_show_deposit_requires_action_mode_and_boolean_flag(mode, flag, expected):
    profile = SimpleNamespace(wallet_connections=[{"chain_id": "solana", "address": TOKEN_A}])
    ui = structured_chat_ui(profile, {"request_mode": mode, "show_deposit": flag})
    assert bool(ui["deposit_card"]) is expected
    if expected:
        assert ui["deposit_card"]["address"] == TOKEN_A
    assert ui["swap_intent"] is None
    assert ui["quick_actions"] == []


def test_deposit_card_requires_a_bound_wallet():
    assert structured_chat_ui(None, {"request_mode": "action", "show_deposit": True})["deposit_card"] is None


def test_flash_history_is_not_reparsed_into_a_declined_trade(monkeypatch):
    from hello_agents.api import trading_chat_ui

    def legacy_parser(*_args, **_kwargs):
        pytest.fail("structured Flash history must not re-enter the prose parser")

    monkeypatch.setattr(trading_chat_ui, "resolve_chat_swap_intent", legacy_parser)
    rows = [
        {"role": "user", "content": "解释用 1 SOL 换 USDC 的费用，别准备交易"},
        {"role": "assistant", "content": "这是费用说明。", "meta": {
            "semantic_schema_version": 1, "swap_intent": None,
        }},
    ]
    assert trading_chat_ui.hydrate_legacy_swap_intents(rows) == rows


def test_flash_history_actions_are_not_reclassified_from_button_wording(monkeypatch):
    from hello_agents.api import trading_chat_ui

    def legacy_filter(*_args, **_kwargs):
        pytest.fail("structured Flash actions must not be filtered by prose")

    monkeypatch.setattr(trading_chat_ui, "_is_actionable_chip", legacy_filter)
    rows = [{"role": "assistant", "content": "成本资料说明", "meta": {
        "actions_schema_version": 1,
        "quick_actions": [{"id": "cost_records", "kind": "message", "label": "解释买入记录", "message": "只读说明买入记录的成本计算方法"}],
    }}]
    assert trading_chat_ui.repair_ungrounded_history_actions(rows) == rows


@pytest.mark.parametrize("initial_control", ["none", "clarify"])
def test_discovery_buy_prefill_starts_buy_clarification_and_completes(initial_control):
    selected = [{"chain": "solana", "symbol": "FRONTIER", "mint": TOKEN_A}]
    first = resolve(
        {
            "request_mode": "action",
            "swap_control": initial_control,
            "swap": {"output_symbol": "FRONTIER", "output_mint": TOKEN_A},
        },
        message="我想买入 FRONTIER，请先让我选择付款资产和数量，再获取报价",
        history=[{"role": "assistant", "meta": {"intent": {"intent": "portfolio_analysis"}}}],
        selected=selected,
    )
    assert first["swap_intent"] is None
    partial = first["swap_clarification"]
    assert partial is not None
    assert partial["output_symbol"] == "FRONTIER"
    assert partial["output_mint"] == TOKEN_A
    assert partial["missing"] == ["input_asset", "amount"]

    text, actions = swap_clarification_ui(partial)
    assert "买入 FRONTIER" in text
    assert "卖出多少 该资产" not in text
    assert [action["message"] for action in actions] == [
        "用 SOL 支付", "用 USDC 支付", "用 USDT 支付",
    ]

    second = resolve(
        {"request_mode": "action", "swap_control": "clarify", "swap": {"input_symbol": "SOL"}},
        message="用 SOL 支付",
        history=[partial_row(partial)],
    )
    assert second["swap_intent"] is None
    second_partial = second["swap_clarification"]
    assert second_partial["missing"] == ["amount"]
    assert second_partial["output_mint"] == TOKEN_A
    second_text, second_actions = swap_clarification_ui(second_partial)
    assert "用 SOL 兑换 FRONTIER" in second_text
    assert [action["label"] for action in second_actions] == [
        "卖出 25%", "卖出 50%", "卖出全部",
    ]

    completed = resolve(
        {"request_mode": "action", "swap_control": "clarify", "swap": {"amount": "0.1"}},
        message="0.1",
        history=[partial_row(second_partial)],
    )
    assert completed["swap_intent"] == build_swap_intent(
        "SOL", "FRONTIER", "0.1", input_mint=SOL, output_mint=TOKEN_A,
    )
    assert completed["swap_clarification"] is None


def test_clarify_with_unrelated_selected_asset_still_cannot_cross_barrier():
    pending = partial_row({"input_symbol": "JUP", "amount": "__ALL__"})
    unrelated = [{"chain": "solana", "symbol": "FRONTIER", "mint": TOKEN_A}]
    result = resolve(
        {"request_mode": "action", "swap_control": "clarify", "swap": {"output_symbol": "USDC"}},
        history=[pending, {"role": "assistant", "meta": {"trade_draft": {"state": "cancelled"}}}],
        selected=unrelated,
    )
    assert result["swap_intent"] is None
    assert result["swap_clarification"] is None


def test_verified_zero_balance_explains_zero_and_suggests_held_payment_assets():
    fresh_wallet = [
        {"symbol": "SOL", "mint": SOL, "decimals": "9"},
        {"symbol": "ACT", "mint": TOKEN_B, "amount": "33.835752", "decimals": "6"},
    ]
    result = resolve_semantic_controls(
        {
            "request_mode": "action",
            "swap_control": "none",
            "swap": {
                "input_symbol": "SOL",
                "output_symbol": "FRONTIER",
                "output_mint": TOKEN_A,
                "amount_percent": "25",
            },
        },
        user_message="卖出 25%",
        history=[],
        wallet_assets=fresh_wallet,
        selected_assets=[{"chain": "solana", "symbol": "FRONTIER", "mint": TOKEN_A}],
        balance_verified=True,
    )
    assert result["swap_intent"] is None
    partial = result["swap_clarification"]
    assert partial["missing"] == ["balance"]
    assert partial["zero_balance"] is True
    text, actions = swap_clarification_ui(partial)
    assert "当前钱包可用 SOL 余额为 0" in text
    assert "暂时无法核实" not in text
    assert actions[0]["label"] == "改用 ACT 支付"
    assert actions[0]["selected_assets"] == [{"chain": "solana", "symbol": "ACT", "mint": TOKEN_B}]
    assert actions[1]["label"] == "重新核对可用余额"

    # Unverified RPC failure still reports unable-to-verify instead of zero balance.
    unverified = resolve_semantic_controls(
        {
            "request_mode": "action",
            "swap_control": "none",
            "swap": {"input_symbol": "SOL", "output_symbol": "USDC", "amount_percent": "25"},
        },
        user_message="卖出 25%",
        history=[],
        wallet_assets=[],
        balance_verified=False,
    )
    assert not unverified["swap_clarification"].get("zero_balance")
    assert "暂时无法核实可用的 SOL 余额" in swap_clarification_ui(unverified["swap_clarification"])[0]

    # Positive balance with unknown precision is still a precision error, not zero balance.
    bad_precision = resolve_semantic_controls(
        {
            "request_mode": "action",
            "swap_control": "none",
            "swap": {"input_symbol": "USDC", "output_symbol": "SOL", "amount_percent": "25"},
        },
        user_message="卖出 25%",
        history=[],
        wallet_assets=[{"symbol": "USDC", "mint": USDC, "amount": "3", "decimals": None}],
        balance_verified=True,
    )
    assert not bad_precision["swap_clarification"].get("zero_balance")
