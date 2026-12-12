from hello_agents.api.post_swap_suggestions import generate_post_swap_suggestions
from hello_agents.api.trading_chat_ui import parse_solana_swap_intent
from hello_agents.solana_trading.constants import SOL_MINT, USDC_MINT


def test_post_swap_suggestions_are_embedded_as_inline_actions():
    result = generate_post_swap_suggestions(
        amount="0.1",
        input_symbol="SOL",
        output_symbol="USDC",
        output_amount="7.5",
        use_llm=False,
    )

    reply = result["reply"]
    assert "**下一步你可以：**" in reply
    assert "说「查看投资组合」" in reply
    assert "说「展示充值二维码」" in reply
    assert len(result["suggestions"]) == 4
    portfolio = result["suggestions"][0]
    assert portfolio["kind"] == "message"
    assert portfolio["message"] == "查看投资组合"
    assert "target" not in portfolio


def test_post_swap_actions_use_exact_amount_pair_and_non_core_mint():
    pump_mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    result = generate_post_swap_suggestions(
        amount="2",
        input_symbol="USDC",
        input_mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        output_symbol="PUMP",
        output_mint=pump_mint,
        output_amount="456.789",
        use_llm=False,
    )

    rendered = str(result["suggestions"])
    assert "456.789 PUMP" in rendered
    assert "2 USDC" in rendered
    assert pump_mint in rendered
    assert "一点" not in rendered
    assert "?" not in rendered


def test_post_swap_actions_never_suggest_more_than_known_output():
    result = generate_post_swap_suggestions(
        amount="0.01",
        input_symbol="SOL",
        output_symbol="USDC",
        output_amount="0.4",
        use_llm=False,
    )

    messages = " ".join(str(item.get("message") or "") for item in result["suggestions"])
    assert "用 1 USDC" not in messages
    assert "用 0.2 USDC 换 SOL" in messages


def test_non_core_reverse_action_is_fully_bound_and_parseable():
    pump_mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    result = generate_post_swap_suggestions(
        amount="2",
        input_symbol="USDC",
        input_mint=USDC_MINT,
        output_symbol="PUMP",
        output_mint=pump_mint,
        output_amount="456.789",
        use_llm=True,
    )

    reverse = next(item for item in result["suggestions"] if item["id"] == "swap_back_half")
    assert reverse["amount"] == "228.3945"
    assert reverse["input_symbol"] == "PUMP"
    assert reverse["input_mint"] == pump_mint
    assert reverse["output_symbol"] == "USDC"
    assert reverse["output_mint"] == USDC_MINT
    assert pump_mint in reverse["message"]
    parsed = parse_solana_swap_intent(reverse["message"])
    assert parsed is not None
    assert parsed["amount"] == "228.3945"
    assert parsed["input_mint"] == pump_mint
    assert parsed["output_mint"] == USDC_MINT
    assert result["source"] == "rules"


def test_missing_output_amount_never_creates_a_guessed_trade_amount():
    pump_mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    result = generate_post_swap_suggestions(
        amount="2",
        input_symbol="USDC",
        output_symbol="PUMP",
        output_mint=pump_mint,
        output_amount="",
        use_llm=False,
    )

    ids = [item["id"] for item in result["suggestions"]]
    assert "verify_receipt" in ids
    assert "swap_back_half" not in ids
    assert "buy_more" not in ids
    rendered = str(result)
    assert "一点" not in rendered
    assert "?" not in rendered


def test_non_core_asset_without_mint_has_no_asset_bound_click_action():
    result = generate_post_swap_suggestions(
        amount="2",
        input_symbol="USDC",
        output_symbol="PUMP",
        output_amount="456.789",
        use_llm=False,
    )

    assert [item["id"] for item in result["suggestions"]] == [
        "portfolio",
        "deposit_qr",
    ]


def test_tiny_output_uses_exact_half_without_an_artificial_minimum():
    result = generate_post_swap_suggestions(
        amount="0.01",
        input_symbol="SOL",
        output_symbol="USDC",
        output_amount="0.00000001",
        use_llm=False,
    )

    reverse = next(item for item in result["suggestions"] if item["id"] == "swap_back_half")
    assert reverse["amount"] == "0.000000005"
    assert "用 0.000000005 USDC 换 SOL" in reverse["message"]


def test_core_symbol_cannot_be_rebound_to_a_supplied_fake_mint():
    fake_mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    result = generate_post_swap_suggestions(
        amount="0.01",
        input_symbol="SOL",
        input_mint=fake_mint,
        output_symbol="USDC",
        output_mint=fake_mint,
        output_amount="1",
        use_llm=False,
    )

    verify = next(item for item in result["suggestions"] if item["id"] == "verify_receipt")
    assert verify["input_mint"] == SOL_MINT
    assert verify["output_mint"] == USDC_MINT
    assert fake_mint not in verify["message"]
