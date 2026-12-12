"""No engine may turn blank content into a persisted successful chat reply."""
import hello_agents.api.follow_up_suggestions as _noa_api_follow_up_suggestions
import hello_agents.trading as _noa_trading

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from hello_agents.trading.intent import IntentResult
from tests.api.test_chat_runtime_guards import _configured_app, _login


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("empty", ["", "  \n  "])
def test_blank_custom_engine_answer_is_recoverable_error(monkeypatch, tmp_path, stream, empty):
    app_module = _configured_app(monkeypatch, tmp_path)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *args, **kwargs: IntentResult(
        "general_qa", "simple", False, 0.9, "test", "rules"
    ))

    class EmptyAssistant:
        _agent = SimpleNamespace(system_prompt="test")
        last_tool_results = []

        def run(self, *_args, **_kwargs):
            return empty

        def run_stream(self, *_args, on_token, **_kwargs):
            on_token(empty)
            return empty

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **kwargs: EmptyAssistant())

    async def forbidden_actions(**kwargs):
        pytest.fail("blank answers must not generate follow-up actions")

    monkeypatch.setattr(_noa_api_follow_up_suggestions, "plan_contextual_follow_up_actions", forbidden_actions)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
            "user_id": uid, "message": "解释本产品的数据来源",
        })
        if stream:
            events = [json.loads(line) for line in response.iter_lines() if line]
            assert events[-1]["type"] == "error"
            assert events[-1]["code"] == "CHAT_SERVICE_UNAVAILABLE"
            assert "重试" in events[-1]["error"]
            assert not any(event["type"] in {"answer_delta", "done"} for event in events)
        else:
            assert response.status_code == 500
            assert response.json()["ok"] is False
            assert response.json()["code"] == "CHAT_SERVICE_UNAVAILABLE"
            assert "重试" in response.json()["error"]
        from hello_agents.api.trading_storage import TradingStorage
        storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
        for session in storage.list_sessions(uid):
            assert not any(row["role"] == "assistant" for row in storage.list_messages(session["id"]))
