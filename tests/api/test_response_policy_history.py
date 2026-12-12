"""Persisted transaction evidence must survive the unknown-status fast path."""
import hello_agents.trading as _noa_trading

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.trading.intent import IntentResult
from hello_agents.trading.response_policy import resolve_verified_safety_reply
from tests.api.test_chat_runtime_guards import _configured_app, _login


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("status", ["success", "failed", "pending"])
def test_existing_trade_status_is_not_replaced_with_unknown_fast_reply(
    monkeypatch, tmp_path, stream, status
):
    app_module = _configured_app(monkeypatch, tmp_path)
    question = "我的交易超时查不到签名，能另建一笔吗？"
    assert resolve_verified_safety_reply(question).policy == "unconfirmed_transaction"
    monkeypatch.setattr(
        _noa_trading, "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "transaction_status", "simple", False, 1.0, "frozen status fixture", "rules"
        ),
    )
    calls = []
    factory_kwargs = []
    reply = f"已读取会话中的交易状态记录（{status}）；请先核对对应记录，不要重复提交。"

    class FrozenAssistant:
        def __init__(self):
            self._agent = SimpleNamespace(system_prompt="", last_tool_results=[])

        def run(self, messages, **_kwargs):
            calls.append(messages)
            return reply

        def run_stream(self, messages, *, on_token, **kwargs):
            answer = self.run(messages, **kwargs)
            on_token(answer)
            return answer

    def factory(**kwargs):
        factory_kwargs.append(kwargs)
        return FrozenAssistant()

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", factory)
    storage = TradingStorage(str(tmp_path / "chat-runtime.db"), migrate_json=False)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)  # isolated, unfunded synthetic authentication only
        session_id = f"status-evidence-{status}"
        historical_content = f"既有交易状态记录：{status}；本地合成测试记录。"
        prior_meta = {"trade_status": {
            "status": status, "stage": "confirmed" if status == "success" else "execute",
            "input_symbol": "SOL", "output_symbol": "USDC", "amount": "0.123",
            "request_id": "synthetic-history-only",
        }}
        storage.create_session(session_id, uid, title="Synthetic status evidence")
        storage.append_messages(session_id, [
            ("user", "核对此前这笔兑换的状态", None),
            ("assistant", historical_content, json.dumps(prior_meta)),
        ])
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={
            "user_id": uid, "session_id": session_id, "message": question,
        })
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line] if stream else []
        answer = events[-1]["response"] if stream else response.json()
        assert answer["reply"] == reply
        assert answer["intent"]["intent"] == "transaction_status"
        assert answer["swap_intent"] is None
        assert len(calls) == len(factory_kwargs) == 1
        assert any(row["content"] == historical_content for row in calls[0])
        assert factory_kwargs[0]["required_tools"] is None
        assert factory_kwargs[0]["bound_connections"]
        if stream:
            assert "".join(row["delta"] for row in events if row["type"] == "answer_delta") == reply
        saved = storage.list_messages(session_id)
        assert saved[1]["meta"] == prior_meta
        assert saved[-1]["content"] == reply
        assert saved[-1]["meta"].get("actions_source") != "unconfirmed_transaction"
