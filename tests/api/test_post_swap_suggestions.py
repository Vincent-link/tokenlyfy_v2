from hello_agents.api.post_swap_suggestions import generate_post_swap_suggestions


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
