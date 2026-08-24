from hello_agents.api.portfolio_analytics import calculate_portfolio_analytics


USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"


def _swap(signature, spent, received, source="external", block_time=1):
    return {
        "signature": signature,
        "type": "Swap",
        "status": "Success",
        "source": source,
        "block_time": block_time,
        "asset_deltas": [spent, received],
    }


def test_stablecoin_buy_produces_weighted_cost_and_noa_source():
    analytics = calculate_portfolio_analytics(
        [{
            "kind": "token",
            "mint": CATE,
            "symbol": "CATE",
            "amount_human": "200",
            "usd_estimate": "6",
        }],
        [_swap(
            "sig1",
            {"mint": USDT, "symbol": "USDT", "amount": "-5"},
            {"mint": CATE, "symbol": "CATE", "amount": "200"},
            "noa_assisted",
        )],
    )
    token = analytics["tokens"][0]
    assert token["source"] == "noa_assisted"
    assert token["cost_basis_status"] == "complete"
    assert token["average_cost_usd"] == 0.025
    assert token["unrealized_pnl_usd"] == 1.0
    assert analytics["summary"]["noa_assisted_position_value_usd"] == 6.0


def test_external_sell_updates_quantity_and_realized_pnl():
    activities = [
        _swap(
            "buy",
            {"mint": USDT, "symbol": "USDT", "amount": "-10"},
            {"mint": CATE, "symbol": "CATE", "amount": "100"},
            "noa_assisted",
            1,
        ),
        _swap(
            "sell",
            {"mint": CATE, "symbol": "CATE", "amount": "-40"},
            {"mint": USDT, "symbol": "USDT", "amount": "6"},
            "external",
            2,
        ),
    ]
    analytics = calculate_portfolio_analytics(
        [{
            "kind": "token",
            "mint": CATE,
            "symbol": "CATE",
            "amount_human": "60",
            "usd_estimate": "9",
        }],
        activities,
    )
    token = analytics["tokens"][0]
    assert token["average_cost_usd"] == 0.1
    assert token["realized_pnl_usd"] == 2.0
    assert token["unrealized_pnl_usd"] == 3.0
    # Selling externally does not rewrite the original acquisition as external.
    assert token["source"] == "noa_assisted"


def test_unsynced_incoming_balance_stays_unknown_instead_of_fake_profit():
    analytics = calculate_portfolio_analytics(
        [{
            "kind": "token",
            "mint": CATE,
            "symbol": "CATE",
            "amount_human": "50",
            "usd_estimate": "4",
        }],
        [],
    )
    token = analytics["tokens"][0]
    assert token["source"] == "imported"
    assert token["cost_basis_status"] == "unknown"
    assert token["unrealized_pnl_usd"] is None
