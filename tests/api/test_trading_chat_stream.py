import importlib
import json

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.trading.intent import IntentResult


def _login(client: TestClient) -> str:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.get(
        "/wallet/auth/nonce",
        params={"address": address},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    signature = base58.b58encode(
        signing_key.sign(nonce["message"].encode()).signature
    ).decode()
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
    return response.json()["user_id"]


def test_chat_stream_emits_sanitized_progress_and_answer(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "stream.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_module, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        app_module,
        "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "asset_discovery", "complex", True, 0.9, "候选资产", "rules"
        ),
    )

    class FakeAssistant:
        class Inner:
            system_prompt = ""

        _agent = Inner()

        def run(self, _messages):
            return "已完成候选资产分析。"

        def run_stream(self, _messages, *, on_token, on_tool_call, **_kwargs):
            on_tool_call("discover_solana_assets")
            for delta in ("已完成", "候选资产", "分析。"):
                on_token(delta)
            return "已完成候选资产分析。"

    monkeypatch.setattr(app_module, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "帮我发现候选资产", "user_id": user_id},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-ndjson")
        events = [json.loads(line) for line in response.iter_lines() if line]

    kinds = [event["type"] for event in events]
    assert kinds[0] == "status"
    assert "intent" in kinds
    assert "answer_delta" in kinds
    assert kinds[-1] == "done"
    answer = "".join(event["delta"] for event in events if event["type"] == "answer_delta")
    assert answer == "已完成候选资产分析。"
    assert [event["delta"] for event in events if event["type"] == "answer_delta"] == [
        "已完成", "候选资产", "分析。"
    ]
    done = events[-1]["response"]
    assert done["analysis_steps"] == [
        "正在同步钱包与会话上下文",
        "已识别需求，正在调用相关链上工具",
        "正在获取 Solana 候选资产",
        "正在生成回答",
        "正在验证与当前结果相关的下一步",
    ]
    assert done["stream_mode"] == "provider_native"
    assert len(done["quick_actions"]) >= 2
    rendered = "\n".join(json.dumps(event).lower() for event in events)
    assert "reasoning_content" not in rendered
    assert '"thinking"' not in rendered


def test_chat_swap_controls_restore_exact_mint_without_fake_wallet_claims(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "swap-control.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_module, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        app_module,
        "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "swap", "simple", False, 0.95, "测试交易控制", "rules"
        ),
    )

    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    assistant_calls = []

    class FakeAssistant:
        class Inner:
            system_prompt = ""

        _agent = Inner()

        def run_stream(self, messages, *, on_token, **_kwargs):
            assistant_calls.append(messages[-1]["content"])
            reply = f"CATE 链上检查结果\n- **Mint**：`{cate_mint}`"
            on_token(reply)
            return reply

    monkeypatch.setattr(app_module, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    def send(message, session_id=None):
        payload = {"message": message, "user_id": user_id}
        if session_id:
            payload["session_id"] = session_id
        with client.stream("POST", "/trading/chat/stream", json=payload) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]
        assert events[-1]["type"] == "done"
        return events[-1]["response"]

    researched = send("请分析 CATE")
    session_id = researched["session_id"]
    assert researched["swap_intent"] is None
    assert assistant_calls == ["请分析 CATE"]

    drafted = send("把 5 USDT 换成 CATE", session_id)
    assert drafted["swap_intent"]["output_mint"] == cate_mint
    assert drafted["swap_intent"]["amount"] == "5"
    assert drafted["swap_intent"]["auto_preview"] is True
    assert "尚未向钱包发送签名请求" in drafted["reply"]
    assert assistant_calls == ["请分析 CATE"]

    quoted = send("查看报价", session_id)
    assert quoted["swap_intent"]["output_mint"] == cate_mint
    assert quoted["swap_intent"]["amount"] == "5"

    confirmed = send("确认这笔交易", session_id)
    assert confirmed["swap_intent"]["output_mint"] == cate_mint
    assert "尚未向钱包发送签名请求" in confirmed["reply"]
    assert "签名请求已发送" not in confirmed["reply"]
    assert assistant_calls == ["请分析 CATE"]

    cancelled = send("取消这笔交易", session_id)
    assert cancelled["swap_intent"] is None
    after_cancel = send("确认这笔交易", session_id)
    assert after_cancel["swap_intent"] is None
    assert "没有可恢复的待确认交易" in after_cancel["reply"]
    assert assistant_calls == ["请分析 CATE"]


def test_chat_session_history_hydrates_legacy_ba_swap_card(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "legacy-history.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_module, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    session_id = "legacy-ba-swap"
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    storage = TradingStorage(str(tmp_path / "legacy-history.db"))
    storage.create_session(session_id, user_id, title="旧版 CATE 交易")
    storage.append_messages(
        session_id,
        [
            ("user", "分析一下 CATE", None),
            ("assistant", f"CATE 链上检查结果\n- **Mint**：`{cate_mint}`", None),
            ("user", "把 5 USDT 换成 CATE", None),
            (
                "assistant",
                "旧版模型生成的交易说明，实际上没有唤起钱包。",
                json.dumps({"swap_intent": None}, ensure_ascii=False),
            ),
        ],
    )

    response = client.get(
        f"/chat/sessions/{session_id}",
        params={"user_id": user_id},
        headers={"x-user-id": user_id},
    )
    assert response.status_code == 200
    messages = response.json()["messages"]
    recovered = messages[-1]["meta"]["swap_intent"]
    assert recovered["amount"] == "5"
    assert recovered["output_mint"] == cate_mint
    assert recovered["auto_preview"] is False


def test_chat_wallet_token_to_usdc_returns_auto_preview_card(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "wallet-token-swap.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_module, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    address = user_id.removeprefix("addr_sol_")
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    TradingStorage(str(db_path), migrate_json=False).update_profile(
        user_id,
        wallet_tokens_snapshot={f"solana:{address}": [{
            "kind": "token", "symbol": "CATE", "mint": cate_mint,
            "amount_human": "229",
        }]},
    )
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "帮我把 100 个 CATE 换成 USDC", "user_id": user_id},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]
    result = events[-1]["response"]
    assert result["swap_intent"]["input_mint"] == cate_mint
    assert result["swap_intent"]["amount"] == "100"
    assert result["swap_intent"]["output_symbol"] == "USDC"
    assert result["swap_intent"]["auto_preview"] is True
    assert "确认交易" in result["reply"]


def test_chat_all_wallet_token_to_usdc_returns_auto_preview_card(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "wallet-token-all-swap.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(app_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(app_module, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app_module, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    address = user_id.removeprefix("addr_sol_")
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    TradingStorage(str(db_path), migrate_json=False).update_profile(
        user_id,
        wallet_tokens_snapshot={f"solana:{address}": [{
            "kind": "token", "symbol": "CATE", "mint": cate_mint,
            "amount_human": "129.324046",
        }]},
    )
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "把 CATE 全部换成 USDC", "user_id": user_id},
    ) as response:
        events = [json.loads(line) for line in response.iter_lines() if line]
    result = events[-1]["response"]
    assert result["swap_intent"]["input_mint"] == cate_mint
    assert result["swap_intent"]["amount"] == "129.324046"
    assert result["swap_intent"]["output_symbol"] == "USDC"
    assert result["swap_intent"]["auto_preview"] is True
