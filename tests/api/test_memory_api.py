from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.trading as _noa_trading

import importlib
import json

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.trading.intent import IntentResult


def _login(client: TestClient, signing_key: SigningKey | None = None) -> tuple[str, SigningKey]:
    key = signing_key or SigningKey.generate()
    address = base58.b58encode(bytes(key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    signature = base58.b58encode(key.sign(nonce["message"].encode()).signature).decode()
    response = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": signature,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert response.status_code == 200
    client.headers.update({"Origin": "http://localhost:5173"})
    return response.json()["user_id"], key


def _stream_json(client: TestClient, message: str, user_id: str, session_id: str | None = None):
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={
            "message": message,
            "user_id": user_id,
            **({"session_id": session_id} if session_id else {}),
        },
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]
    assert events[-1]["type"] == "done"
    return events[-1]["response"], events


def _build_app(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "memory-api.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "general_chat", "simple", False, 0.9, "test", "rules"
        ),
    )
    return app_module, app_module.create_app()


def test_explicit_memory_command_persists_and_is_recalled_in_new_session(tmp_path, monkeypatch):
    app_module, app = _build_app(tmp_path, monkeypatch)
    captured_prompts: list[str] = []

    class FakeAssistant:
        class Inner:
            system_prompt = "base prompt"

        def __init__(self):
            self._agent = self.Inner()

        def run_stream(self, _messages, *, on_token, **_kwargs):
            captured_prompts.append(self._agent.system_prompt)
            on_token("已应用长期偏好。")
            return "已应用长期偏好。"

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())
    client = TestClient(app, base_url="http://localhost:5173")
    user_id, _ = _login(client)

    remembered, remember_events = _stream_json(
        client,
        "请记住我的风险偏好是保守，单笔不超过 50 USDT",
        user_id,
    )
    assert remembered["memory_update"]["action"] == "stored"
    assert "answer_delta" in [event["type"] for event in remember_events]

    listing = client.get("/memory")
    assert listing.status_code == 200
    keys = {item["memory_key"] for item in listing.json()["memories"]}
    assert {"risk_preference", "max_trade_amount"} <= keys

    normal, _ = _stream_json(client, "帮我寻找 Solana 候选资产", user_id)
    assert normal["context_usage"]["recalled_memories"] >= 2
    assert captured_prompts
    assert "风险偏好：保守" in captured_prompts[-1]
    assert "50 USDT" in captured_prompts[-1]
    assert "不是交易授权" in captured_prompts[-1]


def test_implicit_memory_is_proposed_then_confirmed_via_api(tmp_path, monkeypatch):
    app_module, app = _build_app(tmp_path, monkeypatch)
    captured_prompts: list[str] = []

    class FakeAssistant:
        class Inner:
            system_prompt = ""

        def __init__(self):
            self._agent = self.Inner()

        def run_stream(self, _messages, *, on_token, **_kwargs):
            captured_prompts.append(self._agent.system_prompt)
            on_token("明白。")
            return "明白。"

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())
    client = TestClient(app, base_url="http://localhost:5173")
    user_id, _ = _login(client)
    response, _ = _stream_json(client, "我的风险偏好是保守", user_id)
    proposal = response["memory_update"]
    assert proposal["action"] == "proposed"
    assert "服务端尚未保存" in captured_prompts[-1]
    assert "是否长期保存由用户在界面卡片中确认" in captured_prompts[-1]
    assert client.get("/memory").json()["memories"] == []

    confirmed = client.post(
        "/memory",
        json={
            "candidates": proposal["items"],
            "session_id": response["session_id"],
            "source_message_id": response["assistant_message_id"],
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["memory"]["memory_key"] == "risk_preference"
    detail = client.get(
        f"/chat/sessions/{response['session_id']}",
        params={"user_id": user_id},
    )
    assert detail.status_code == 200
    assistant_message = detail.json()["messages"][-1]
    assert assistant_message["meta"]["memory_update"]["action"] == "stored"

    memory_ids = [item["id"] for item in confirmed.json()["memories"]]
    forgotten = client.post(
        "/memory/forget",
        json={
            "memory_ids": memory_ids,
            "session_id": response["session_id"],
            "source_message_id": response["assistant_message_id"],
        },
    )
    assert forgotten.status_code == 200
    detail_after = client.get(
        f"/chat/sessions/{response['session_id']}",
        params={"user_id": user_id},
    ).json()
    assert detail_after["messages"][-1]["meta"]["memory_update"]["action"] == "forgotten"

    dismissed_response, _ = _stream_json(client, "我平时只看 SOL", user_id)
    dismissed_proposal = dismissed_response["memory_update"]
    assert dismissed_proposal["action"] == "proposed"
    dismissed = client.post(
        "/memory/proposal-dismiss",
        json={
            "session_id": dismissed_response["session_id"],
            "source_message_id": dismissed_response["assistant_message_id"],
        },
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["memory_update"]["action"] == "rejected"
    dismissed_detail = client.get(
        f"/chat/sessions/{dismissed_response['session_id']}",
        params={"user_id": user_id},
    ).json()
    assert dismissed_detail["messages"][-1]["meta"]["memory_update"] == {
        "action": "rejected",
        "title": "仅本次使用，未保存长期记忆",
        "items": [],
    }


def test_memory_api_enforces_wallet_isolation_and_supports_delete(tmp_path, monkeypatch):
    _, app = _build_app(tmp_path, monkeypatch)
    owner_client = TestClient(app, base_url="http://localhost:5173")
    owner_id, _ = _login(owner_client)
    stored, _ = _stream_json(owner_client, "记住我主要关注 SOL", owner_id)
    memory_id = stored["memory_update"]["items"][0]["id"]

    other_client = TestClient(app, base_url="http://localhost:5173")
    _login(other_client)
    assert other_client.get("/memory").json()["memories"] == []
    assert other_client.delete(f"/memory/{memory_id}").status_code == 404

    preview = owner_client.get("/memory/context-preview", params={"q": "SOL"})
    assert preview.status_code == 200
    assert preview.json()["memories"][0]["id"] == memory_id
    deleted = owner_client.delete(f"/memory/{memory_id}")
    assert deleted.status_code == 200
    assert owner_client.get("/memory").json()["memories"] == []


def test_memory_api_rejects_invalid_batch_without_partial_write(tmp_path, monkeypatch):
    _, app = _build_app(tmp_path, monkeypatch)
    client = TestClient(app, base_url="http://localhost:5173")
    _login(client)
    response = client.post(
        "/memory",
        json={
            "candidates": [
                {
                    "namespace": "shared",
                    "memory_type": "watchlist",
                    "memory_key": "watchlist:SOL",
                    "content": "关注资产：SOL",
                },
                {
                    "namespace": "trading",
                    "memory_type": "constraint",
                    "memory_key": "invalid",
                    "content": "无效候选",
                    "importance": "high",
                },
            ]
        },
    )
    assert response.status_code == 400
    assert client.get("/memory").json()["memories"] == []
