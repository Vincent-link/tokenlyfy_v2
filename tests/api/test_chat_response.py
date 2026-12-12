import copy
import json

import pytest
from fastapi.testclient import TestClient

from hello_agents.agents.tool_use_agent import TOOL_PROTOCOL_RECOVERY_REPLY
from hello_agents.api.chat_response import repair_protocol_artifact_history
from hello_agents.api.trading_storage import TradingStorage
from tests.api.test_chat_runtime_guards import _configured_app, _login


@pytest.mark.parametrize("content", ["<tool_call>", "<tool_call", '```xml\n<tool_call>{"name":"get_balance"}</tool_call>\n```'])
def test_old_protocol_reply_becomes_retryable_without_changing_stored_data(content):
    rows = [{"id": 2, "role": "assistant", "content": content, "created_at": "original", "meta": {
        "reply_state": "complete", "quick_actions": [{"kind": "trade_control", "control": "confirm"}],
        "swap_intent": {"amount": "1"}, "trade_draft": {"state": "awaiting_confirmation"},
        "deposit_card": {"address": "old"}, "price_alert_draft": {"symbol": "SOL"},
        "intent": {"intent": "general_qa"},
    }}]
    original = copy.deepcopy(rows)
    fixed = repair_protocol_artifact_history(rows)[0]
    assert rows == original
    assert fixed["id"] == 2 and fixed["created_at"] == "original"
    assert fixed["content"] == TOOL_PROTOCOL_RECOVERY_REPLY
    assert fixed["meta"]["reply_state"] == "recoverable_error"
    assert fixed["meta"]["retryable"] is True
    assert fixed["meta"]["error_code"] == "TOOL_EVIDENCE_UNAVAILABLE"
    assert fixed["meta"]["quick_actions"] == []
    assert all(fixed["meta"][key] is None for key in ("swap_intent", "trade_draft", "deposit_card", "price_alert_draft"))
    assert fixed["meta"]["intent"] == original[0]["meta"]["intent"]


def test_user_text_and_normal_explanations_are_not_rewritten():
    rows = [
        {"role": "user", "content": "<tool_call>"},
        {"role": "assistant", "content": "不要把 <tool_call> 当作查询完成。", "meta": {"reply_state": "complete"}},
        {"role": "assistant", "content": "当前余额为 1 SOL。", "meta": None},
    ]
    assert repair_protocol_artifact_history(rows) == rows


def test_history_endpoint_repairs_legacy_marker_without_writing_database(monkeypatch, tmp_path):
    app_module = _configured_app(monkeypatch, tmp_path)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        storage = TradingStorage(str(tmp_path / "chat-runtime.db"))
        storage.create_session("old-marker-session", uid)
        storage.append_messages("old-marker-session", [
            ("user", "根据我当前连接的钱包，简要分析持仓与风险", None),
            ("assistant", "<tool_call>", json.dumps({"reply_state": "complete", "semantic_schema_version": 1, "actions_schema_version": 1})),
        ])
        response = client.get("/chat/sessions/old-marker-session", params={"user_id": uid})
        assert response.status_code == 200
        answer = response.json()["messages"][-1]
        assert answer["content"] == TOOL_PROTOCOL_RECOVERY_REPLY
        assert answer["meta"]["retryable"] is True
        assert answer["meta"]["reply_state"] == "recoverable_error"
        assert storage.list_messages("old-marker-session")[-1]["content"] == "<tool_call>"
        assert storage.list_messages("old-marker-session")[-1]["meta"]["reply_state"] == "complete"
