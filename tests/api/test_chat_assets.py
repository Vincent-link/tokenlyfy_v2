import json

import pytest

from hello_agents.api.chat_assets import parse_selected_assets, selected_assets_from_meta, message_with_asset_context
from hello_agents.api.chat_runtime import ChatRequestProblem
from hello_agents.api.context_budget import prepare_session_context
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.trading.intent import _intent_context


ASSET = {"chain": "solana", "symbol": "PUMP", "mint": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"}


def test_asset_selection_has_identity_only_and_is_not_an_execution_request():
    assert parse_selected_assets([{**ASSET, "symbol": " pump ", "amount": "999", "source": "verified", "price": 42}]) == [ASSET]
    assert parse_selected_assets([ASSET, ASSET]) == [ASSET]
    assert parse_selected_assets(None) == []
    assert selected_assets_from_meta(json.dumps({"selected_assets": [ASSET]})) == [ASSET]
    assert selected_assets_from_meta({"selected_assets": [{**ASSET, "chain": "base"}]}) == []
    with pytest.raises(ChatRequestProblem):
        parse_selected_assets([{**ASSET, "symbol": "SOL"}])


def test_readonly_analysis_and_later_context_receive_the_selected_mint(tmp_path):
    db = TradingStorage(str(tmp_path / "selection.db"))
    db.create_session("selection", "test", title="PUMP")
    db.append_messages("selection", [("user", "分析 PUMP 风险", json.dumps({"selected_assets": [ASSET]}))])
    context = prepare_session_context(db, "selection")
    content = context["messages"][0]["content"]
    assert content == message_with_asset_context("分析 PUMP 风险", [ASSET])
    assert ASSET["mint"] in content
    assert db.list_messages("selection")[0]["content"] == "分析 PUMP 风险"
    flash = _intent_context("继续分析它", db.list_messages("selection"), [])
    assert flash["history"][0]["asset_refs"][0]["mint"] == ASSET["mint"]
