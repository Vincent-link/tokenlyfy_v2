import json

import pytest

from hello_agents.api.portfolio_analytics import SOL_MINT, calculate_portfolio_analytics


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


@pytest.mark.parametrize("include_zero_balance", [False, True])
@pytest.mark.parametrize("proceeds,profit", [("15", 5.0), ("7", -3.0), ("10", 0.0)])
def test_closed_position_realized_profit_survives_absent_or_zero_wallet_row(
    include_zero_balance, proceeds, profit
):
    current = [{"mint": USDT, "symbol": "USDT", "amount_human": proceeds, "usd_estimate": proceeds}]
    if include_zero_balance:
        current.append({"mint": CATE, "symbol": "CATE", "amount_human": "0", "usd_estimate": "0"})
    activities = [
        _swap("buy", {"mint": USDT, "symbol": "USDT", "amount": "-10"},
              {"mint": CATE, "symbol": "CATE", "amount": "100"}, "noa_assisted", 1),
        _swap("sell", {"mint": CATE, "symbol": "CATE", "amount": "-100"},
              {"mint": USDT, "symbol": "USDT", "amount": proceeds}, "external", 2),
    ]
    analytics = calculate_portfolio_analytics(current, activities)
    assert analytics["summary"]["realized_pnl_usd"] == profit
    assert analytics["summary"]["unrealized_pnl_usd"] == 0.0
    assert analytics["closed_positions"] == [{"mint": CATE, "symbol": "CATE", "realized_pnl_usd": profit}]


def test_empty_wallet_keeps_all_recorded_realized_profit():
    activities = [
        _swap("buy", {"mint": USDT, "symbol": "USDT", "amount": "-10"},
              {"mint": CATE, "symbol": "CATE", "amount": "100"}, block_time=1),
        _swap("sell", {"mint": CATE, "symbol": "CATE", "amount": "-100"},
              {"mint": USDT, "symbol": "USDT", "amount": "15"}, block_time=2),
    ]
    analytics = calculate_portfolio_analytics([], activities)
    assert analytics["tokens"] == []
    assert analytics["summary"]["realized_pnl_usd"] == 5.0
    assert analytics["closed_positions"][0]["realized_pnl_usd"] == 5.0


def test_open_and_closed_positions_contribute_realized_profit_once_each():
    other = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    activities = [
        _swap("buy-cate", {"mint": USDT, "symbol": "USDT", "amount": "-10"},
              {"mint": CATE, "symbol": "CATE", "amount": "100"}, block_time=1),
        _swap("buy-pump", {"mint": USDT, "symbol": "USDT", "amount": "-20"},
              {"mint": other, "symbol": "PUMP", "amount": "200"}, block_time=2),
        _swap("sell-cate", {"mint": CATE, "symbol": "CATE", "amount": "-100"},
              {"mint": USDT, "symbol": "USDT", "amount": "15"}, block_time=3),
        _swap("sell-pump", {"mint": other, "symbol": "PUMP", "amount": "-100"},
              {"mint": USDT, "symbol": "USDT", "amount": "12"}, block_time=4),
    ]
    analytics = calculate_portfolio_analytics(
        [{"mint": other, "symbol": "PUMP", "amount_human": "100", "usd_estimate": "15"}], activities,
    )
    assert analytics["summary"]["realized_pnl_usd"] == 7.0
    assert analytics["summary"]["unrealized_pnl_usd"] == 5.0
    assert analytics["tokens"][0]["realized_pnl_usd"] == 2.0
    assert analytics["closed_positions"] == [{"mint": CATE, "symbol": "CATE", "realized_pnl_usd": 5.0}]


def _token(mint, symbol, quantity, usd=None):
    return {"mint": mint, "symbol": symbol, "amount_human": quantity, "usd_estimate": usd}


def _fee_evidence(activity, lamports=0, historical_price=None):
    row = {**activity, "fee_evidence_version": 1, "wallet_fee_lamports": lamports, "fee_payer": "test-wallet"}
    if historical_price is not None:
        row["historical_sol_price"] = {"usd": historical_price, "source": "historical-test-fixture", "block_time": activity["block_time"]}
    return row


def _buy_sol():
    return _fee_evidence(_swap(
        "buy-sol", {"mint": USDT, "symbol": "USDT", "amount": "-100"},
        {"mint": SOL_MINT, "symbol": "SOL", "amount": "1"}, block_time=1,
    ))


def _failed_fee(lamports=100_000_000, price="200"):
    return _fee_evidence({
        "signature": "failed-tx", "status": "Failed", "type": "Failed", "block_time": 2,
        "asset_deltas": [],
    }, lamports=lamports, historical_price=price)


def test_empty_history_and_verified_zero_fees_are_complete():
    empty = calculate_portfolio_analytics([], [])
    assert empty["summary"]["net_pnl_usd"] == 0
    assert empty["summary"]["net_pnl_status"] == "complete"
    assert empty["fees"] == {
        "paid_sol": 0, "priced_usd": 0, "total_usd": 0,
        "unknown_count": 0, "unpriced_count": 0, "unknown_basis_count": 0,
        "paid_count": 0, "disposal_pnl_usd": 0, "coverage": "complete",
        "known_cost_usd": 0, "estimated_price_count": 0,
    }
    unknown_holding = calculate_portfolio_analytics([_token(CATE, "CATE", "10", "2")], [])
    assert unknown_holding["summary"]["net_pnl_usd"] is None
    assert unknown_holding["summary"]["net_pnl_status"] == "unknown"


def test_sponsored_transaction_does_not_charge_another_wallet_fee():
    buy = _fee_evidence(_swap("buy", {"mint": USDT, "symbol": "USDT", "amount": "-10"},
                              {"mint": CATE, "symbol": "CATE", "amount": "100"}))
    buy.update(fee_lamports=50_000, fee_payer="sponsor-wallet")
    result = calculate_portfolio_analytics([_token(CATE, "CATE", "100", "15")], [buy])
    assert result["fees"]["paid_sol"] == 0
    assert result["fees"]["paid_count"] == 0
    assert result["fees"]["total_usd"] == 0
    assert result["summary"]["net_pnl_usd"] == 5


@pytest.mark.parametrize("price,fee_usd,disposal", [("200", 20, 10), ("300", 30, 20), ("50", 5, -5)])
def test_fee_disposal_and_expense_cancel_to_removed_basis_without_double_deduction(price, fee_usd, disposal):
    result = calculate_portfolio_analytics(
        [_token(SOL_MINT, "SOL", "0.9", "180")], [_buy_sol(), _failed_fee(price=price)],
    )
    assert result["tokens"][0]["known_quantity"] == 0.9
    assert result["tokens"][0]["cost_basis_usd"] == 90
    assert result["summary"]["realized_pnl_usd"] == 0
    assert result["summary"]["unrealized_pnl_usd"] == 90
    assert result["fees"]["paid_sol"] == 0.1
    assert result["fees"]["total_usd"] == fee_usd
    assert result["fees"]["disposal_pnl_usd"] == disposal
    assert result["fees"]["disposal_pnl_usd"] - result["fees"]["total_usd"] == -10
    assert result["summary"]["net_pnl_usd"] == 80
    assert result["summary"]["net_pnl_status"] == "complete"


def test_failed_transaction_ignores_asset_changes_but_pays_network_fee():
    failed = _failed_fee()
    failed["asset_deltas"] = [{"mint": SOL_MINT, "symbol": "SOL", "amount": "-500"}]
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.9", "180")], [_buy_sol(), failed])
    assert result["fees"]["paid_count"] == 1
    assert result["summary"]["net_pnl_usd"] == 80


def test_same_transaction_sol_purchase_prices_fee_and_removes_inventory_once():
    buy = {**_buy_sol(), "wallet_fee_lamports": 10_000_000}
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.99", "118.8")], [buy])
    assert result["fees"]["total_usd"] == 1
    assert result["fees"]["disposal_pnl_usd"] == 0
    assert result["fees"]["unknown_basis_count"] == 0
    assert result["tokens"][0]["known_quantity"] == 0.99
    assert result["tokens"][0]["cost_basis_usd"] == 99
    assert result["summary"]["unrealized_pnl_usd"] == 19.8
    assert result["summary"]["net_pnl_usd"] == 18.8


def test_same_transaction_sol_sale_separates_trading_profit_fee_disposal_and_expense():
    sale = _fee_evidence(_swap(
        "sell-sol", {"mint": SOL_MINT, "symbol": "SOL", "amount": "-0.5"},
        {"mint": USDT, "symbol": "USDT", "amount": "100"}, block_time=2,
    ), lamports=10_000_000)
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.49", "98")], [_buy_sol(), sale])
    assert result["summary"]["realized_pnl_usd"] == 50
    assert result["summary"]["unrealized_pnl_usd"] == 49
    assert result["fees"]["total_usd"] == 2
    assert result["fees"]["disposal_pnl_usd"] == 1
    assert result["summary"]["net_pnl_usd"] == 98


def test_unpriced_fee_never_uses_current_sol_snapshot_price():
    result = calculate_portfolio_analytics(
        [_token(SOL_MINT, "SOL", "0.9", "180")], [_buy_sol(), _failed_fee(price=None)],
    )
    assert result["fees"]["paid_sol"] == 0.1
    assert result["fees"]["priced_usd"] == 0
    assert result["fees"]["total_usd"] is None
    assert result["fees"]["unpriced_count"] == 1
    assert result["fees"]["unknown_basis_count"] == 0
    assert result["fees"]["coverage"] == "partial"
    assert result["summary"]["net_pnl_usd"] is None


def test_unknown_fee_sol_basis_blocks_net_even_when_fee_usd_is_known():
    transfer = _fee_evidence({
        "signature": "transfer", "status": "Success", "type": "Transaction", "block_time": 1,
        "asset_deltas": [{"mint": SOL_MINT, "symbol": "SOL", "amount": "1"}],
    })
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.9", "180")], [transfer, _failed_fee()])
    assert result["fees"]["total_usd"] == 20
    assert result["fees"]["unknown_basis_count"] == 1
    assert result["fees"]["disposal_pnl_usd"] == 0
    assert result["summary"]["net_pnl_usd"] is None


@pytest.mark.parametrize("wallet_fee", [None, -1, float("nan"), float("inf"), True, "5000", 1.5])
def test_invalid_wallet_fee_evidence_is_unknown_not_zero(wallet_fee):
    activity = {**_failed_fee(), "wallet_fee_lamports": wallet_fee}
    result = calculate_portfolio_analytics([], [activity])
    assert result["fees"]["unknown_count"] == 1
    assert result["fees"]["paid_sol"] == 0
    assert result["fees"]["total_usd"] is None
    assert result["fees"]["coverage"] == "unknown"
    assert result["summary"]["net_pnl_usd"] is None


@pytest.mark.parametrize("version", [None, 0, True])
def test_legacy_or_invalid_fee_version_cannot_claim_known_network_cost(version):
    activity = {**_failed_fee(), "fee_evidence_version": version, "fee_lamports": 100_000_000}
    result = calculate_portfolio_analytics([], [activity])
    assert result["fees"]["unknown_count"] == 1
    assert result["fees"]["total_usd"] is None
    assert result["summary"]["net_pnl_usd"] is None


def test_duplicate_signature_does_not_repeat_inventory_or_fee_and_prefers_verified_copy():
    paid = _failed_fee()
    legacy = {**paid, "fee_evidence_version": 0}
    result = calculate_portfolio_analytics(
        [_token(SOL_MINT, "SOL", "0.9", "180")], [_buy_sol(), legacy, _buy_sol(), paid, paid],
    )
    assert result["history_transaction_count"] == 2
    assert result["fees"]["paid_sol"] == 0.1
    assert result["fees"]["paid_count"] == 1
    assert result["fees"]["unknown_count"] == 0
    assert result["summary"]["net_pnl_usd"] == 80


@pytest.mark.parametrize("evidence", [
    {"usd": "200", "source": "", "block_time": 2},
    {"usd": "200", "source": "fixture", "block_time": 3},
    {"usd": "NaN", "source": "fixture", "block_time": 2},
    {"usd": "-200", "source": "fixture", "block_time": 2},
])
def test_historical_fee_price_requires_finite_positive_value_source_and_matching_time(evidence):
    paid = {**_failed_fee(), "historical_sol_price": evidence}
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.9", "180")], [_buy_sol(), paid])
    assert result["fees"]["unpriced_count"] == 1
    assert result["fees"]["total_usd"] is None
    assert result["summary"]["net_pnl_usd"] is None


def test_stablecoin_symbol_cannot_fake_usd_cost_or_fee_conversion():
    swap = _fee_evidence(_swap(
        "fake-usdt", {"mint": SOL_MINT, "symbol": "SOL", "amount": "-0.1"},
        {"mint": CATE, "symbol": "USDT", "amount": "10"}, block_time=2,
    ), lamports=10_000_000)
    result = calculate_portfolio_analytics(
        [_token(SOL_MINT, "SOL", "0.89", "178"), _token(CATE, "USDT", "10", "10")], [_buy_sol(), swap],
    )
    assert result["fees"]["unpriced_count"] == 1
    assert result["tokens"][1]["cost_basis_usd"] == 10  # Carried SOL cost, not the fake symbol's dollar value.
    assert result["summary"]["realized_pnl_usd"] == 0
    assert result["summary"]["net_pnl_usd"] is None


def test_multileg_transaction_does_not_manufacture_a_fee_exchange_rate():
    swap = _fee_evidence(_swap(
        "multi", {"mint": SOL_MINT, "symbol": "SOL", "amount": "-0.1"},
        {"mint": USDT, "symbol": "USDT", "amount": "20"}, block_time=2,
    ), lamports=10_000_000)
    swap["asset_deltas"].append({"mint": CATE, "symbol": "CATE", "amount": "1"})
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", "0.89", "178")], [_buy_sol(), swap])
    assert result["fees"]["unpriced_count"] == 1
    assert result["summary"]["net_pnl_usd"] is None


def test_missing_wallet_row_is_not_a_closed_position_when_ledger_still_has_quantity():
    result = calculate_portfolio_analytics([], [_buy_sol()])
    assert result["closed_positions"] == []
    assert result["summary"]["net_pnl_usd"] is None


@pytest.mark.parametrize("quantity,usd", [("0.8", "160"), ("1", None), ("NaN", "200"), ("1", "-200")])
def test_unexplained_snapshot_gap_or_invalid_valuation_blocks_complete_net(quantity, usd):
    result = calculate_portfolio_analytics([_token(SOL_MINT, "SOL", quantity, usd)], [_buy_sol()])
    assert result["summary"]["net_pnl_usd"] is None


def test_fully_sold_unknown_basis_stays_unknown_even_with_zero_verified_fees():
    sell = _fee_evidence(_swap(
        "unknown-sale", {"mint": CATE, "symbol": "CATE", "amount": "-100"},
        {"mint": USDT, "symbol": "USDT", "amount": "15"}, block_time=1,
    ))
    result = calculate_portfolio_analytics([_token(USDT, "USDT", "15", "15")], [sell])
    assert result["fees"]["coverage"] == "complete"
    assert result["summary"]["net_pnl_usd"] is None


def test_fee_only_record_without_position_basis_is_not_a_closed_sol_position():
    result = calculate_portfolio_analytics([], [_failed_fee()])
    assert result["fees"]["unknown_basis_count"] == 1
    assert result["closed_positions"] == []


@pytest.mark.parametrize("field", ["amount_human", "usd_estimate"])
def test_out_of_float_range_snapshot_values_never_escape_as_infinity(field):
    current = {**_token(SOL_MINT, "SOL", "1", "200"), field: "1e999"}
    result = calculate_portfolio_analytics([current], [_buy_sol()])
    assert result["summary"]["net_pnl_usd"] is None
    json.dumps(result, allow_nan=False)


def test_out_of_float_range_fee_valuation_stays_unpriced_and_json_safe():
    fee = _failed_fee(lamports=2**64 - 1, price="1e308")
    result = calculate_portfolio_analytics([], [fee])
    assert result["fees"]["unpriced_count"] == 1
    assert result["fees"]["priced_usd"] == 0
    assert result["fees"]["total_usd"] is None
    assert result["summary"]["net_pnl_usd"] is None
    json.dumps(result, allow_nan=False)
