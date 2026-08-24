from hello_agents.api.trading_storage import TradingStorage


def test_trade_attribution_is_scoped_to_authenticated_user(tmp_path):
    storage = TradingStorage(str(tmp_path / "attribution.db"), migrate_json=False)
    storage.record_trade_attribution(
        signature="sig-1",
        user_id="addr_sol_wallet-a",
        wallet_address="wallet-a",
        session_id="session-a",
        request_id="request-a",
        input_symbol="USDT",
        output_symbol="CATE",
        input_amount="5",
    )

    found = storage.get_trade_attributions("addr_sol_wallet-a", ["sig-1"])
    assert found["sig-1"]["source"] == "noa_assisted"
    assert found["sig-1"]["session_id"] == "session-a"
    assert storage.get_trade_attributions("addr_sol_wallet-b", ["sig-1"]) == {}
