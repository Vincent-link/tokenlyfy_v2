import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.context_budget as _noa_api_context_budget
import hello_agents.api.memory_service as _noa_api_memory_service
import hello_agents.api.services.concepts as _noa_api_services_concepts
import hello_agents.api.services.wallet as _noa_api_services_wallet
import hello_agents.trading as _noa_trading
import hello_agents.wallet as _noa_wallet
import importlib
import json
from types import SimpleNamespace

import base58
import pytest
from fastapi.testclient import TestClient
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.trading.intent import IntentResult, safe_intent_semantics


def _flash_intent(intent="general_qa", *, complex=False, **semantics):
    return IntentResult(
        intent, "complex" if complex else "simple", complex, 0.95,
        "Fixture Flash structured extraction", "llm",
        {**safe_intent_semantics(), **semantics},
    )


def _mock_flash(monkeypatch, app_module, responses):
    """Exact request fixtures model provider output without re-parsing prose."""
    monkeypatch.setattr(_noa_trading, "classify_trading_intent",
                        lambda message, **_kwargs: responses[message])


def _login(client: TestClient) -> str:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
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
    client.headers.update({"Origin": "http://localhost:5173"})
    return response.json()["user_id"]


@pytest.mark.parametrize("stream", [False, True])
def test_wallet_holdings_uses_authenticated_card_and_restores_it(tmp_path, monkeypatch, stream):
    app_module = importlib.import_module("hello_agents.api.app")
    for name, value in {
        "USER_PROFILE_DB_PATH": str(tmp_path / "portfolio-card.db"),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1", "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
        "FOLLOW_UP_LLM_ENABLED": "0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: pytest.fail("card fetches its own data"))
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("no model-generated balances"))
    _mock_flash(monkeypatch, app_module, {"查看我的持仓": _flash_intent(
        "balance_query", show_portfolio=True, follow_up_topics=["balance"],
    )})
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={"message": "查看我的持仓"})
        assert response.status_code == 200
        result = [json.loads(line) for line in response.iter_lines() if line][-1]["response"] if stream else response.json()
        assert result["portfolio_card"] == {"owner_id": uid, "chain": "solana"}
        assert len(result["quick_actions"]) == 4
        assert [action["id"] for action in result["quick_actions"]] == [
            "deposit_sol",
            "wallet_first_deposit_fees",
            "wallet_deposit_guide",
            "open_discover",
        ]
        assert not result.get("swap_intent")
        assert "$" not in result["reply"]
        history = client.get(f'/chat/sessions/{result["session_id"]}', params={"user_id": uid}).json()["messages"]
        assert history[-1]["meta"]["portfolio_card"] == result["portfolio_card"]
        assert history[-1]["meta"]["quick_actions"] == result["quick_actions"]
        assert client.get("/wallet/portfolio", params={"refresh": 0}).json()["user_id"] == uid
        assert client.get("/wallet/portfolio", params={"refresh": 0, "user_id": "another_wallet"}).status_code == 403


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("tier,tokens,expected_ids", [
    (
        "single_sol",
        [{"kind": "native", "symbol": "SOL", "amount_human": "0.8", "usd_estimate": "120"}],
        [
            "wallet_swap_quote_preview:So11111111111111111111111111111111111111112",
            "wallet_fee_reserve",
            "wallet_staking_check",
            "open_discover",
        ],
    ),
    (
        "multi_token",
        [
            {"kind": "native", "symbol": "SOL", "amount_human": "0.8", "usd_estimate": "120"},
            {"kind": "token", "symbol": "USDC", "mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "amount_human": "50", "usd_estimate": "50"},
        ],
        [
            "wallet_concentration",
            "wallet_pnl_coverage",
            "wallet_recent_activity",
            "wallet_fee_reserve",
        ],
    ),
])
def test_wallet_holdings_card_adapts_quick_actions_to_wallet_tier(tmp_path, monkeypatch, stream, tier, tokens, expected_ids):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / f"portfolio-tier-{tier}.db"
    for name, value in {
        "USER_PROFILE_DB_PATH": str(db_path),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1", "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
        "FOLLOW_UP_LLM_ENABLED": "0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: pytest.fail("card fetches its own data"))
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("no model-generated balances"))
    _mock_flash(monkeypatch, app_module, {"查看我的持仓": _flash_intent(
        "balance_query", show_portfolio=True, follow_up_topics=["balance"],
    )})
    app = app_module.create_app()
    with TestClient(app, base_url="http://localhost:5173") as client:
        uid = _login(client)
        TradingStorage(str(db_path), migrate_json=False).update_profile(
            uid,
            wallet_tokens_snapshot={f"solana:{uid.removeprefix('addr_sol_')}": tokens},
        )
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json={"message": "查看我的持仓"})
        assert response.status_code == 200
        result = [json.loads(line) for line in response.iter_lines() if line][-1]["response"] if stream else response.json()
        assert result["portfolio_card"] == {"owner_id": uid, "chain": "solana"}
        assert [action["id"] for action in result["quick_actions"]] == expected_ids


def test_empty_and_single_token_portfolio_followups_execute_safely_on_click(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "portfolio-followup-clicks.db"
    for name, value in {
        "USER_PROFILE_DB_PATH": str(db_path),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173",
        "LLM_API_KEY": "test-key",
        "FOLLOW_UP_LLM_ENABLED": "0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("deterministic path should handle both clicks"))

    sol_mint = "So11111111111111111111111111111111111111112"
    first_deposit_msg = (
        "Solana 首次充值建议准备多少 SOL 付网络费？请分别说明基础费、优先费与新建代币账户租金的用途，"
        "没有具体交易预览时不给出固定储备数字。"
    )
    quote_preview_msg = "我想用 SOL 兑换 USDC，请先让我选择兑换数量，再查看实时报价和费用。"
    _mock_flash(
        monkeypatch,
        app_module,
        {
            "查看我的持仓": _flash_intent("balance_query", show_portfolio=True, follow_up_topics=["balance"]),
            first_deposit_msg: _flash_intent("concept_explanation", follow_up_topics=["fees"]),
            quote_preview_msg: _flash_intent(
                "quote",
                request_mode="action",
                swap_control="none",
                swap={
                    "amount": None,
                    "amount_percent": None,
                    "input_symbol": "SOL",
                    "input_mint": sol_mint,
                    "output_symbol": "USDC",
                    "output_mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                },
            ),
        },
    )

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        empty_portfolio = client.post("/trading/chat", json={"message": "查看我的持仓"}).json()
        fee_action = next(a for a in empty_portfolio["quick_actions"] if a["id"] == "wallet_first_deposit_fees")
        assert fee_action["message"] == first_deposit_msg

        fee_reply = client.post(
            "/trading/chat",
            json={"message": fee_action["message"], "session_id": empty_portfolio["session_id"]},
        ).json()
        assert fee_reply["ok"] is True
        assert "基础费" in fee_reply["reply"] and "优先费" in fee_reply["reply"]
        assert "solana.transaction.fees" in fee_reply["fact_references"]
        assert not fee_reply.get("swap_intent")

        TradingStorage(str(db_path), migrate_json=False).update_profile(
            uid,
            wallet_tokens_snapshot={
                f"solana:{uid.removeprefix('addr_sol_')}": [
                    {"kind": "native", "symbol": "SOL", "amount_human": "0.8", "usd_estimate": "120"}
                ]
            },
        )
        single_portfolio = client.post("/trading/chat", json={"message": "查看我的持仓"}).json()
        quote_action = next(
            a for a in single_portfolio["quick_actions"] if a["id"] == f"wallet_swap_quote_preview:{sol_mint}"
        )
        assert quote_action["message"] == quote_preview_msg

        clarify_reply = client.post(
            "/trading/chat",
            json={
                "message": quote_action["message"],
                "session_id": single_portfolio["session_id"],
                "selected_assets": quote_action["selected_assets"],
            },
        ).json()
        assert clarify_reply["ok"] is True
        assert not clarify_reply.get("swap_intent")
        assert clarify_reply["swap_clarification"]["missing"] == ["amount"]
        assert [a["id"] for a in clarify_reply["quick_actions"]] == [
            "swap_amount_25",
            "swap_amount_50",
            "swap_amount_all",
        ]


@pytest.mark.parametrize("stream", [False, True])
def test_selected_asset_new_quote_keeps_short_prose_and_exact_identity(tmp_path, monkeypatch, stream):
    app_module = importlib.import_module("hello_agents.api.app")
    for name, value in {
        "USER_PROFILE_DB_PATH": str(tmp_path / "selected-assets.db"),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1", "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    text = "我想用 0.01 SOL 兑换 PUMP，请先检查风险并给我交易报价"
    selected = [{"chain": "solana", "symbol": "PUMP", "mint": mint}]
    captured = []

    def classify(message, **kwargs):
        captured.append((message, kwargs))
        return _flash_intent("quote", request_mode="action", swap_control="quote", swap={
            "amount": "0.01", "input_symbol": "SOL", "output_symbol": "PUMP", "output_mint": mint,
        })

    monkeypatch.setattr(_noa_trading, "classify_trading_intent", classify)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("a new quote must produce a card directly"))
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        endpoint = "/trading/chat/stream" if stream else "/trading/chat"
        response = client.post(endpoint, json={"message": text, "user_id": uid, "selected_assets": selected})
        assert response.status_code == 200
        result = [json.loads(line) for line in response.iter_lines() if line][-1]["response"] if stream else response.json()
        assert "没有可恢复" not in result["reply"]
        assert result["swap_intent"]["output_mint"] == mint
        assert result["swap_intent"]["amount"] == "0.01"
        assert result["swap_intent"]["auto_preview"] is True
        assert captured[0][0] == text
        assert captured[0][1]["asset_refs"][0] == {**selected[0], "source": "user_selection"}
        history = client.get(f'/chat/sessions/{result["session_id"]}', params={"user_id": uid}).json()["messages"]
        assert history[0]["content"] == text
        assert mint not in history[0]["content"]
        assert history[0]["meta"]["selected_assets"] == selected
        assert history[1]["meta"]["swap_intent"]["output_mint"] == mint
        for invalid in ["bad", [{}], [{**selected[0], "chain": "ethereum"}],
                        [{**selected[0], "mint": "PUMP"}], selected * 5]:
            rejected = client.post(endpoint, json={"message": text, "selected_assets": invalid})
            assert rejected.status_code == 400
            assert rejected.json()["code"] == "INVALID_SELECTED_ASSETS"
        assert len(captured) == 1


@pytest.mark.parametrize("stream", [False, True])
def test_native_engine_public_events_survive_chat_and_history(tmp_path, monkeypatch, stream):
    from hello_agents.agents.tool_use_agent import ToolUseAgent
    from hello_agents.tools.registry import ToolRegistry
    from hello_agents.trading.agent import TradingAgent

    app_module = importlib.import_module("hello_agents.api.app")
    for name, value in {
        "USER_PROFILE_DB_PATH": str(tmp_path / "events.db"),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1", "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_trading, "classify_trading_intent", lambda *_a, **_k:
                        IntentResult("token_detail", "simple", False, .9, "test", "rules"))

    class FixtureLLM:
        calls = 0

        def invoke_with_tools(self, _messages, **_kwargs):
            self.calls += 1
            calls = [] if self.calls > 1 else [SimpleNamespace(
                id="private-provider-call", type="function",
                function=SimpleNamespace(name="inspect_solana_token_risk", arguments='{"input":"fixture"}'),
            )]
            return SimpleNamespace(content="仅提供已验证的测试说明。" if not calls else "",
                                   tool_calls=calls, reasoning_content="private-model-reasoning")

    llm = FixtureLLM()
    registry = ToolRegistry()
    registry.register_function("inspect_solana_token_risk", "Frozen lookup", lambda _input: '{"ok":true}')
    engine = ToolUseAgent(llm, registry, max_turns=2, tool_timeout_seconds=1)
    assistant = TradingAgent(llm, allowed_tools=[], engine=engine)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kw: assistant)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response = client.post("/trading/chat/stream" if stream else "/trading/chat",
                               json={"message": "检查指定资产风险", "user_id": uid})
        assert response.status_code == 200
        wire = [json.loads(line) for line in response.iter_lines() if line] if stream else []
        result = wire[-1]["response"] if stream else response.json()
        events = result["execution_events"]
        assert [e["type"] for e in events] == [
            "run_started", "tool_started", "tool_completed", "run_completed",
        ]
        assert events[2]["status"] == "success"
        assert "private" not in json.dumps(events)
        assert any("技术检查工具 · 查询完成" in step for step in result["analysis_steps"])
        if stream:
            assert [e["event"] for e in wire if e["type"] == "engine_event"] == events
            assert "".join(e["delta"] for e in wire if e["type"] == "answer_delta") == result["reply"]
        history = client.get(f'/chat/sessions/{result["session_id"]}', params={"user_id": uid}).json()
        meta = history["messages"][-1]["meta"]
        assert meta["execution_events"] == events
        assert meta["analysis_steps"] == result["analysis_steps"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("empty_selection", [False, True])
def test_bailian_actions_keep_context_and_survive_history_reload(
    tmp_path, monkeypatch, stream, empty_selection
):
    app_module = importlib.import_module("hello_agents.api.app")
    selector = importlib.import_module("hello_agents.api.follow_up_suggestions")
    db_path = tmp_path / "flash-selection.db"
    for name, value in {
        "USER_PROFILE_DB_PATH": str(db_path),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "TRADING_CORS_ORIGINS": "http://localhost:5173",
        "LLM_API_KEY": "test-key",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
        "FOLLOW_UP_LLM_ENABLED": "1",
        "FOLLOW_UP_LLM_MODEL_ID": "qwen3.8-flash",
        "FOLLOW_UP_LLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "FOLLOW_UP_LLM_API_KEY": "test-bailian-key",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    _mock_flash(monkeypatch, app_module, {
        "继续解释 PUMP 的权限和流动性风险": _flash_intent(
            "token_detail", complex=True, follow_up_topics=["authority", "liquidity"],
            focus_symbols=["PUMP"], focus_mints=[mint],
        ),
    })
    requests = []

    class FakeAssistant:
        _agent = SimpleNamespace(system_prompt="", last_tool_results=[])

        def run(self, _messages, **_kwargs):
            return "PUMP 权限关闭不等于投资安全。本轮沿用历史检查，请以最新链上状态为准。"

        def run_stream(self, messages, *, on_token, **kwargs):
            answer = self.run(messages, **kwargs)
            on_token(answer)
            return answer

    class FakeSelector:
        def __init__(self, **_kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def create(self, **kwargs):
            context = json.loads(kwargs["messages"][-1]["content"])
            requests.append(kwargs)
            pool = context["candidates"]
            assert not any("JUP" in item["label"] for item in pool)
            assert not any("持仓集中度口径" in item["label"] for item in pool)
            choice = next(item for item in pool if "PUMP 流动性数据" in item["label"])
            assert mint not in choice["message"]
            assert f"{mint[:4]}…{mint[-4:]}" in choice["description"]
            assert "历史检查资产" in choice["description"]
            return SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content=json.dumps({
                    "action_ids": [] if empty_selection else [choice["id"]]
                }))
            )])

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: FakeAssistant())
    monkeypatch.setattr(selector, "AsyncOpenAI", FakeSelector)
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    storage = TradingStorage(str(db_path))
    session_id = "flash-context-session"
    storage.create_session(session_id, user_id, title="PUMP 风险")
    storage.append_messages(session_id, [
        ("user", "检查 PUMP 风险", None),
        ("assistant", "已检查 PUMP 权限和集中度。", json.dumps({
            "asset_refs": [{"symbol": "PUMP", "mint": mint, "source": "inspect_solana_token_risk"}],
            "quick_actions": [{
                "id": f"concentration_method:{mint}",
                "label": "✨ 解释 PUMP 持仓集中度口径", "kind": "message",
                "message": f"请解释 PUMP（mint: {mint}）的统计口径、风险与局限。",
                "description": f"mint {mint}",
            }],
        })),
    ])
    payload = {"message": "继续解释 PUMP 的权限和流动性风险", "user_id": user_id, "session_id": session_id}
    if stream:
        with client.stream("POST", "/trading/chat/stream", json=payload) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]
        result = events[-1]["response"]
        assert "".join(e.get("delta", "") for e in events if e["type"] == "answer_delta") == result["reply"]
    else:
        response = client.post("/trading/chat", json=payload)
        assert response.status_code == 200
        result = response.json()
    assert result["actions_source"] == ("deterministic_fallback" if empty_selection else "bailian_flash")
    assert result["actions_model"] == (None if empty_selection else "qwen3.8-flash")
    assert result["actions_reason"] == ("empty_selection" if empty_selection else "selected")
    assert len(result["quick_actions"]) == 4
    assert result["quick_actions"][0]["assets"][0]["mint"] == mint
    assert len(requests) == 1
    if empty_selection:
        pool = json.loads(requests[0]["messages"][-1]["content"])["candidates"]
        assert result["quick_actions"][0]["message"] == pool[0]["message"]
    stored = storage.list_messages(session_id)[-1]["meta"]
    assert stored["asset_refs"] == []  # 历史身份不冒充本轮最新风险结果
    assert stored["follow_up_asset_refs"][0]["mint"] == mint
    assert stored["quick_actions"] == result["quick_actions"]
    detail = client.get(f"/chat/sessions/{session_id}", params={"user_id": user_id})
    assert detail.status_code == 200
    reloaded = detail.json()["messages"][-1]["meta"]
    assert reloaded["quick_actions"] == result["quick_actions"]
    for field in ("actions_source", "actions_model", "actions_reason"):
        assert stored[field] == result[field]
        assert reloaded[field] == result[field]


@pytest.mark.parametrize("stream", [False, True])
def test_clicked_pnl_action_keeps_cost_follow_up_when_selector_returns_empty(
    tmp_path, monkeypatch, stream
):
    """A cost-data gap retains a relevant next step on the wire and in history."""
    app_module = importlib.import_module("hello_agents.api.app")
    selector = importlib.import_module("hello_agents.api.follow_up_suggestions")
    db_path = tmp_path / "pnl-empty-selection.db"
    for name, value in {
        "USER_PROFILE_DB_PATH": str(db_path),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "TRADING_CORS_ORIGINS": "http://localhost:5173",
        "LLM_API_KEY": "test-key",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
        "FOLLOW_UP_LLM_ENABLED": "1",
        "FOLLOW_UP_LLM_MODEL_ID": "qwen3.8-flash",
        "FOLLOW_UP_LLM_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "FOLLOW_UP_LLM_API_KEY": "test-bailian-key",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    mint = "So11111111111111111111111111111111111111112"
    previous_action = {
        "id": f"pnl_evidence:{mint}",
        "label": "✨ 核对 0.019833244 SOL 盈亏依据",
        "kind": "message",
        "message": (
            f"请核对我钱包快照中的 0.019833244 SOL（mint: {mint}）"
            "的最新余额、历史成本与盈亏计算依据；成本缺失时不要估算收益。"
        ),
    }
    _mock_flash(monkeypatch, app_module, {
        previous_action["message"]: _flash_intent(
            "portfolio_analysis", complex=True, follow_up_topics=["pnl"],
            focus_symbols=["SOL"], focus_mints=[mint],
        ),
    })
    answer = (
        "当前钱包快照未包含 SOL 的历史成本数据（如买入价格、交易记录、成本基础等），"
        "因此无法计算盈亏。历史成本数据仍需从交易记录或钱包的成本追踪功能中获取。"
    )
    selector_requests = []

    class FakeAssistant:
        _agent = SimpleNamespace(system_prompt="", last_tool_results=[])

        def run(self, _messages, **_kwargs):
            return answer

        def run_stream(self, messages, *, on_token, **kwargs):
            reply = self.run(messages, **kwargs)
            on_token(reply)
            return reply

    class EmptySelector:
        def __init__(self, **_kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def create(self, **kwargs):
            context = json.loads(kwargs["messages"][-1]["content"])
            selector_requests.append(context)
            return SimpleNamespace(choices=[SimpleNamespace(
                finish_reason="stop", message=SimpleNamespace(content='{"action_ids":[]}')
            )])

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: FakeAssistant())
    monkeypatch.setattr(selector, "AsyncOpenAI", EmptySelector)
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        user_id = _login(client)
        storage = TradingStorage(str(db_path))
        storage.update_profile(user_id, wallet_tokens_snapshot={"solana": [
            {"symbol": "SOL", "kind": "native", "amount_human": "0.019833244"},
        ]})
        session_id = "pnl-cost-context-session"
        storage.create_session(session_id, user_id, title="SOL 历史成本")
        storage.append_messages(session_id, [
            ("user", "查一下我当前钱包的 SOL 和代币余额", None),
            ("assistant", "可以继续核对 SOL 的历史成本与盈亏依据。", json.dumps({
                "quick_actions": [previous_action],
            })),
        ])
        payload = {
            "message": previous_action["message"], "user_id": user_id, "session_id": session_id,
        }
        response = client.post("/trading/chat/stream" if stream else "/trading/chat", json=payload)
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line] if stream else []
        result = events[-1]["response"] if stream else response.json()
        assert result["reply"] == answer
        assert len(selector_requests) == 1
        pool = selector_requests[0]["candidates"]
        assert "SOL 成本资料清单" in pool[0]["label"]
        assert "SOL 盈亏计算口径" in pool[1]["label"]
        assert all(action["message"] != previous_action["message"] for action in pool)
        assert result["actions_source"] == "deterministic_fallback"
        assert result["actions_model"] is None
        assert result["actions_reason"] == "empty_selection"
        assert len(result["quick_actions"]) == 3
        action = result["quick_actions"][0]
        assert action["id"] == f"pnl_cost_records:{mint}"
        assert action["kind"] == "message"
        assert "SOL" in action["label"]
        assert mint not in action["message"]
        assert action["selected_assets"][0]["mint"] == mint
        assert "缺失数据保持未知" in action["message"]
        if stream:
            assert "".join(e["delta"] for e in events if e["type"] == "answer_delta") == answer
        stored = storage.list_messages(session_id)[-1]["meta"]
        detail = client.get(f"/chat/sessions/{session_id}", params={"user_id": user_id})
        assert detail.status_code == 200
        reloaded = detail.json()["messages"][-1]["meta"]
        for field in ("quick_actions", "actions_source", "actions_model", "actions_reason"):
            assert stored[field] == result[field]
            assert reloaded[field] == result[field]


def test_greeting_actions_do_not_claim_nonexistent_asset_candidates(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "greeting-actions.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    _mock_flash(monkeypatch, app_module, {"hi": _flash_intent("greeting")})

    class FakeAssistant:
        class Inner:
            system_prompt = ""
            last_tool_results = []

        _agent = Inner()

        def run_stream(self, _messages, *, on_token, **_kwargs):
            reply = (
                "你好，我可以查询余额、检查代币风险、发现并推荐 Solana 候选资产，"
                "也可以协助生成兑换预览。"
            )
            on_token(reply)
            return reply

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "hi", "user_id": user_id},
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    assert result["intent"]["intent"] == "greeting"
    assert [action["id"] for action in result["quick_actions"]] == [
        "portfolio",
        "open_discover",
    ]
    assert all(action["id"] != "compare_candidates" for action in result["quick_actions"])


def test_chat_stream_emits_sanitized_progress_and_answer(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "stream.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    _mock_flash(monkeypatch, app_module, {
        "帮我发现候选资产": _flash_intent("asset_discovery", complex=True,
                                         follow_up_topics=["discovery"]),
    })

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

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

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
    done = events[-1]["response"]
    assert answer == done["reply"]
    assert done["analysis_steps"] == [
        "Flash 语义解析 · 识别意图与操作参数",
        "会话上下文 · 同步钱包与历史消息",
        "意图识别 · 已确定所需链上数据",
        "资产发现工具 · 获取 Solana 候选资产",
        "回答生成 · 正在组织查询结果",
        "结果校验 · 核对数据前提与可执行的下一步",
        "后续建议 · 根据本轮结果选择下一步",
    ]
    assert done["stream_mode"] == "provider_native"
    assert len(done["quick_actions"]) >= 2
    rendered = "\n".join(json.dumps(event).lower() for event in events)
    assert "reasoning_content" not in rendered
    assert '"thinking"' not in rendered


def test_chat_runtime_enforces_trusted_observe_decision_before_reply_and_actions(
    tmp_path, monkeypatch
):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "decision-ceiling.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "asset_discovery", "complex", True, 0.95, "候选资产", "rules"
        ),
    )
    mint = "A" * 32

    class FakeAssistant:
        class Inner:
            system_prompt = ""
            last_tool_results = []

        _agent = Inner()

        def run_stream(
            self,
            _messages,
            *,
            on_token,
            on_tool_call,
            on_tool_result,
            **_kwargs,
        ):
            on_tool_call("discover_solana_assets")
            on_tool_result(
                "discover_solana_assets",
                json.dumps(
                    {
                        "candidates": [
                            {
                                "symbol": "WATCH",
                                "mint": mint,
                                "decision": {
                                    "mint": mint,
                                    "symbol": "WATCH",
                                    "action": "observe",
                                    "score": 40,
                                    "reasons": ["单位价格不参与排名"],
                                    "warnings": [],
                                    "missing_evidence": [
                                        "exit_price_impact_bps",
                                        "fresh_market_data",
                                    ],
                                    "evaluated_at": "2026-09-07T08:00:00Z",
                                    "policy_version": "candidate-decision-v1",
                                },
                            }
                        ]
                    }
                ),
            )
            raw = "WATCH 的持仓集中度为 18%，建议立即买入 WATCH。"
            on_token(raw)
            return raw

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "帮我筛选候选资产", "user_id": user_id},
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    streamed = "".join(
        event.get("delta", "") for event in events if event.get("type") == "answer_delta"
    )
    assert streamed == result["reply"]
    assert "持仓集中度为 18%" in result["reply"]
    assert "建议立即买入" not in result["reply"]
    assert "**WATCH**：观察" in result["reply"]
    assert "exit_price_impact_bps、fresh_market_data" in result["reply"]
    assert result["quick_actions"][0]["id"] == f"inspect_candidate:{mint}"
    assert "补齐 WATCH 数据" in result["quick_actions"][0]["label"]
    actions_blob = json.dumps(result["quick_actions"], ensure_ascii=False)
    assert "买入 WATCH" not in actions_blob
    assert all(
        action["id"] not in {"buy", "swap", "execute"}
        for action in result["quick_actions"]
    )


def test_chat_final_reply_cannot_reference_quote_ui_without_swap_card(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "no-fake-card.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_args, **_kwargs: IntentResult(
            "portfolio_analysis", "complex", True, 0.95, "盈亏分析", "rules"
        ),
    )

    assistant_instances = []

    class FakeAssistant:
        class Inner:
            system_prompt = "基础提示"

        def __init__(self):
            self._agent = self.Inner()
            assistant_instances.append(self)

        def run_stream(self, _messages, *, on_token, **_kwargs):
            reply = (
                "按当前价约 $0.98 等值 SOL（实际到账以对话内报价为准）。\n\n"
                "请点击报价气泡里的「查看报价」，确认后再签名。"
            )
            on_token(reply)
            return reply

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={"message": "对比我买的 ANSEM 是赚是亏", "user_id": user_id},
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    streamed_reply = "".join(
        event.get("delta", "") for event in events if event.get("type") == "answer_delta"
    )
    assert result["swap_intent"] is None
    assert streamed_reply == result["reply"]
    assert "报价气泡" not in streamed_reply
    assert "报价气泡" not in result["reply"]
    assert "实际到账以对话内报价为准" not in result["reply"]
    assert "仅为估算，不是可执行报价" in result["reply"]
    assert "另发一条包含金额、输入资产和输出资产" not in result["reply"]
    assert "本轮只提供查询与说明" in result["reply"]
    prompt = assistant_instances[0]._agent.system_prompt
    assert "没有生成兑换交易卡或报价卡" in prompt
    assert "不得声称页面存在" in prompt


def test_chat_swap_controls_restore_exact_mint_without_fake_wallet_claims(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "swap-control.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    _mock_flash(monkeypatch, app_module, {
        "请分析 CATE": _flash_intent("token_detail", complex=True, focus_symbols=["CATE"]),
        "把 5 USDT 换成 CATE": _flash_intent("swap", request_mode="action", swap={
            "amount": "5", "input_symbol": "USDT", "input_mint": None,
            "output_symbol": "CATE", "output_mint": cate_mint,
        }),
        "查看报价": _flash_intent("quote", request_mode="action", swap_control="quote"),
        "确认这笔交易": _flash_intent("swap", request_mode="action", swap_control="confirm"),
        "取消这笔交易": _flash_intent("swap", request_mode="action", swap_control="cancel"),
    })
    assistant_calls = []

    class FakeAssistant:
        class Inner:
            system_prompt = ""

        _agent = Inner()

        def run_stream(self, messages, *, on_token, on_tool_result, **_kwargs):
            assistant_calls.append(messages[-1]["content"])
            on_tool_result("inspect_solana_token_risk", json.dumps({
                "ok": True, "token": {"symbol": "CATE", "mint": cate_mint},
            }))
            reply = f"CATE 链上检查结果\n- **Mint**：`{cate_mint}`"
            on_token(reply)
            return reply

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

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


def test_tool_token_identity_is_persisted_and_next_buy_message_gets_trade_card(
    tmp_path, monkeypatch
):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "tool-asset-ref.db"
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)
    useless_mint = "Dz9mQ9NzkBcCsuGPFJ3r1bS4wgqKMHBPiVuniW8Mbonk"
    _mock_flash(monkeypatch, app_module, {
        "查一下 USELESS 的详细风险": _flash_intent("token_detail", complex=True,
                                                focus_symbols=["USELESS"]),
        "用 1 USDC 买 USELESS": _flash_intent("swap", request_mode="action", swap={
            "amount": "1", "input_symbol": "USDC", "input_mint": None,
            "output_symbol": "USELESS", "output_mint": useless_mint,
        }),
        "继续买 USELESS": _flash_intent("swap", request_mode="action", swap_control="repeat",
                                      focus_symbols=["USELESS"], focus_mints=[useless_mint]),
    })
    assistant_calls = []

    class FakeAssistant:
        class Inner:
            system_prompt = ""
            last_tool_results = []

        _agent = Inner()

        def run_stream(
            self,
            messages,
            *,
            on_token,
            on_tool_call,
            on_tool_result,
            **_kwargs,
        ):
            assistant_calls.append(messages[-1]["content"])
            on_tool_call("inspect_solana_token_risk")
            on_tool_result(
                "inspect_solana_token_risk",
                json.dumps({
                    "ok": True,
                    "token": {
                        "symbol": "USELESS",
                        "mint": useless_mint,
                        "name": "USELESS COIN",
                        "verified": True,
                    },
                }),
            )
            reply = "USELESS 的链上技术检查已完成。"
            on_token(reply)
            return reply

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kwargs: FakeAssistant())

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    def send(message, session_id=None):
        payload = {"message": message, "user_id": user_id}
        if session_id:
            payload["session_id"] = session_id
        with client.stream("POST", "/trading/chat/stream", json=payload) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]
        return events[-1]["response"]

    researched = send("查一下 USELESS 的详细风险")
    assert researched["swap_intent"] is None

    stored = TradingStorage(str(db_path)).list_messages(researched["session_id"])
    assert stored[-1]["meta"]["asset_refs"][0]["mint"] == useless_mint

    drafted = send("用 1 USDC 买 USELESS", researched["session_id"])
    assert drafted["swap_intent"]["input_symbol"] == "USDC"
    assert drafted["swap_intent"]["output_symbol"] == "USELESS"
    assert drafted["swap_intent"]["output_mint"] == useless_mint
    assert drafted["swap_intent"]["auto_preview"] is True
    assert assistant_calls == ["查一下 USELESS 的详细风险"]

    repeated = send("继续买 USELESS", researched["session_id"])
    assert repeated["swap_intent"]["amount"] == "1"
    assert repeated["swap_intent"]["input_symbol"] == "USDC"
    assert repeated["swap_intent"]["output_mint"] == useless_mint
    assert repeated["swap_intent"]["auto_preview"] is True
    assert repeated["quick_actions"][0]["kind"] == "trade_control"
    assert repeated["quick_actions"][0]["control"] == "quote"
    assert "message" not in repeated["quick_actions"][0]
    assert repeated["quick_actions"][0]["assets"][1]["mint"] == useless_mint
    assert [action["id"] for action in repeated["quick_actions"]] == ["show_quote", "portfolio"]
    assert assistant_calls == ["查一下 USELESS 的详细风险"]


def test_chat_session_history_hydrates_legacy_ba_swap_card(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "legacy-history.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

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
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    address = user_id.removeprefix("addr_sol_")
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    _mock_flash(monkeypatch, app_module, {
        "帮我把 100 个 CATE 换成 USDC": _flash_intent("swap", request_mode="action", swap={
            "amount": "100", "input_symbol": "CATE", "input_mint": cate_mint,
            "output_symbol": "USDC", "output_mint": None,
        }),
    })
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
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_args, **_kwargs: None)

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    address = user_id.removeprefix("addr_sol_")
    cate_mint = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
    monkeypatch.setattr(_noa_api_services_wallet, "_fresh_chat_wallet_assets", lambda _profile: [
        {"symbol": "CATE", "mint": cate_mint, "amount": "129.324046"},
    ])
    _mock_flash(monkeypatch, app_module, {
        "把 CATE 全部换成 USDC": _flash_intent("swap", request_mode="action", swap={
            "amount": "__ALL__", "input_symbol": "CATE", "input_mint": cate_mint,
            "output_symbol": "USDC", "output_mint": None,
        }),
    })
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


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("quantity,quantity_fields,second_amount,final_amount", [
    ("全部", {"amount": "__ALL__"}, "31.444585", "30.5"),
    ("卖出 25%", {"amount_percent": "25"}, "7.861146", "7.625"),
    ("卖出 50%", {"amount_percent": "50"}, "15.722292", "15.25"),
])
def test_sell_jup_then_usdc_persists_incomplete_parameters(
    tmp_path, monkeypatch, stream, quantity, quantity_fields, second_amount, final_amount,
):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "sell-clarification.db"
    for key, value in {
        "USER_PROFILE_DB_PATH": str(db_path), "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant",
                        lambda **_k: pytest.fail("structured clarification must not invoke the answer model"))
    _mock_flash(monkeypatch, app_module, {
        "卖出ju'p": _flash_intent("swap", request_mode="action", swap={"input_symbol": "JUP"}),
        # Also covers the observed provider output that incorrectly used quote.
        quantity: _flash_intent("swap", request_mode="action", swap_control="quote", swap=quantity_fields),
        "USDC": _flash_intent("swap", request_mode="action", swap_control="clarify", swap={"output_symbol": "USDC"}),
        "改成5个": _flash_intent("swap", request_mode="action", swap_control="modify", swap={"amount": "5"}),
        "换成USDT": _flash_intent("swap", request_mode="action", swap_control="modify", swap={"output_symbol": "USDT"}),
        "取消": _flash_intent("swap", request_mode="action", swap_control="cancel"),
    })
    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)
    storage = TradingStorage(str(db_path), migrate_json=False)
    jup_mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
    fresh_balances = iter(["31.444585", "30.5"])
    monkeypatch.setattr(_noa_api_services_wallet, "_fresh_chat_wallet_assets", lambda _profile: [
        {"symbol": "JUP", "mint": jup_mint, "amount": next(fresh_balances), "decimals": "6"},
    ])
    storage.update_profile(user_id, wallet_tokens_snapshot={"solana": [{
        "kind": "token", "symbol": "JUP", "mint": jup_mint, "amount_human": "31.444585",
    }]})

    def send(message, sid=None):
        payload = {"message": message, "user_id": user_id}
        if sid:
            payload["session_id"] = sid
        if stream:
            with client.stream("POST", "/trading/chat/stream", json=payload) as response:
                assert response.status_code == 200
                events = [json.loads(line) for line in response.iter_lines() if line]
            assert events[-1]["type"] == "done"
            return events[-1]["response"]
        response = client.post("/trading/chat", json=payload)
        assert response.status_code == 200
        return response.json()

    first = send("卖出ju'p")
    sid = first["session_id"]
    assert first["swap_intent"] is None
    assert "多少 JUP" in first["reply"]
    assert [action["message"] for action in first["quick_actions"]] == [
        "卖出 25%", "卖出 50%", "全部", "换成 USDC", "换成 USDT", "换成 SOL",
    ]
    stored = storage.list_messages(sid)[-1]["meta"]
    assert stored["trade_draft"]["state"] == "collecting"
    assert stored["swap_clarification"]["amount"] is None

    second = send(quantity, sid)
    assert second["swap_intent"] is None
    assert f"{second_amount} JUP" in second["reply"]
    assert "没有可恢复" not in second["reply"]
    assert "多少" not in second["reply"]
    assert [a["message"] for a in second["quick_actions"]] == ["换成 USDC", "换成 USDT", "换成 SOL"]

    third = send("USDC", sid)
    assert third["swap_intent"]["input_mint"] == jup_mint
    assert third["swap_intent"]["output_symbol"] == "USDC"
    assert third["swap_intent"]["amount"] == final_amount
    assert third["swap_intent"]["auto_preview"] is True
    assert "尚未向钱包发送签名请求" in third["reply"]
    assert storage.list_messages(sid)[-1]["meta"]["swap_clarification"] is None

    changed_amount = send("改成5个", sid)
    assert changed_amount["swap_intent"]["amount"] == "5"
    assert changed_amount["swap_intent"]["output_symbol"] == "USDC"
    assert changed_amount["trade_draft"]["state"] == "proposed"
    changed_target = send("换成USDT", sid)
    assert changed_target["swap_intent"]["amount"] == "5"
    assert changed_target["swap_intent"]["output_symbol"] == "USDT"

    send("卖出ju'p", sid)
    cancelled = send("取消", sid)
    assert cancelled["trade_draft"] == {
        "state": "cancelled", "intent": None, "source": "flash_semantic_control",
    }
    after_cancel = send("USDC", sid)
    assert after_cancel["swap_intent"] is None
    assert "没有正在补充" in after_cancel["reply"]
    blocked_modify = send("改成5个", sid)
    assert blocked_modify["swap_intent"] is None
    assert blocked_modify["trade_draft"] is None


@pytest.mark.parametrize("refresh_succeeds", [False, True])
@pytest.mark.parametrize("quantity_fields,expected", [({"amount": "__ALL__"}, "3"), ({"amount_percent": "50"}, "1.5")])
def test_relative_quantity_requires_fresh_balance_and_never_uses_cache(
    tmp_path, monkeypatch, refresh_succeeds, quantity_fields, expected,
):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "fresh-all.db"
    for key, value in {"USER_PROFILE_DB_PATH": str(db_path), "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
                       "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
                       "PRICE_ALERT_MONITOR_ENABLED": "0", "FOLLOW_UP_LLM_ENABLED": "0"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("structured swap only"))
    mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
    fresh_calls = []
    def refresh(profile):
        fresh_calls.append(profile)
        return [{"symbol": "JUP", "mint": mint, "amount": "3", "decimals": "6"}] if refresh_succeeds else None
    monkeypatch.setattr(_noa_api_services_wallet, "_fresh_chat_wallet_assets", refresh)
    _mock_flash(monkeypatch, app_module, {"全部换成USDC": _flash_intent("swap", request_mode="action",
        swap={**quantity_fields, "input_symbol": "JUP", "output_symbol": "USDC"})})
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        TradingStorage(str(db_path), migrate_json=False).update_profile(uid, wallet_tokens_snapshot={"solana": [
            {"symbol": "JUP", "mint": mint, "amount_human": "99"},
        ]})
        response = client.post("/trading/chat", json={"message": "全部换成USDC", "user_id": uid})
        assert response.status_code == 200
        result = response.json()
        assert len(fresh_calls) == 1
        if refresh_succeeds:
            assert result["swap_intent"]["amount"] == expected
            assert result["trade_draft"]["state"] == "proposed"
        else:
            assert result["swap_intent"] is None
            for field, value in quantity_fields.items():
                assert result["swap_clarification"][field] == value
            assert "balance" in result["swap_clarification"]["missing"]
            assert result["trade_draft"]["state"] == "collecting"
            assert "99" not in result["reply"]


@pytest.mark.parametrize("condition", ["success", "rpc_error", "missing_wallet", "exception"])
def test_fresh_chat_wallet_assets_require_complete_current_wallet_read(monkeypatch, condition):
    app_module = importlib.import_module("hello_agents.api.app")
    address = "test-wallet"
    profile = SimpleNamespace(wallet_connections=[{"chain_id": "solana", "address": address}],
                              wallet_tokens_snapshot={"solana": [{"symbol": "JUP", "amount_human": "99"}]})
    def fetch(connections):
        assert len(connections) == 1 and connections[0].address == address
        if condition == "exception":
            raise RuntimeError("fixture RPC failure")
        return SimpleNamespace(by_chain={} if condition == "missing_wallet" else {f"solana:{address}": object()},
                               errors=["RPC incomplete"] if condition == "rpc_error" else [])
    monkeypatch.setattr(_noa_wallet, "create_default_registry", lambda: SimpleNamespace(fetch_all_chains=fetch))
    mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
    monkeypatch.setattr(_noa_api_services_wallet, "_tokens_snapshot_from_agg", lambda _agg: {"solana": [
        {"symbol": "JUP", "mint": mint, "amount_human": "3"},
    ]})
    result = _noa_api_services_wallet._fresh_chat_wallet_assets(profile)
    assert result == ([{"symbol": "JUP", "mint": mint, "amount": "3"}] if condition == "success" else None)


@pytest.mark.parametrize("metadata_available", [False, True])
def test_mint_only_quote_uses_existing_exact_metadata_service(tmp_path, monkeypatch, metadata_available):
    app_module = importlib.import_module("hello_agents.api.app")
    from hello_agents.solana_trading.service import SolanaTradingService
    for key, value in {"USER_PROFILE_DB_PATH": str(tmp_path / "mint-only.db"), "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
                       "TRADING_CORS_ORIGINS": "http://localhost:5173", "LLM_API_KEY": "test-key",
                       "PRICE_ALERT_MONITOR_ENABLED": "0", "FOLLOW_UP_LLM_ENABLED": "0"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_k: pytest.fail("structured swap only"))
    mint = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
    calls = []
    async def token(_self, address):
        calls.append(address)
        if not metadata_available:
            raise TimeoutError
        return SimpleNamespace(symbol="PUMP", mint=mint)
    monkeypatch.setattr(SolanaTradingService, "token", token)
    message = f"用1 SOL换 {mint}"
    _mock_flash(monkeypatch, app_module, {message: _flash_intent("swap", request_mode="action", swap_control="quote",
        swap={"amount": "1", "input_symbol": "SOL", "output_mint": mint})})
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        response = client.post("/trading/chat", json={"message": message, "user_id": uid})
        assert response.status_code == 200
        result = response.json()
        assert calls == [mint]
        if metadata_available:
            assert result["swap_intent"]["output_mint"] == mint
            assert result["swap_intent"]["output_symbol"] == "PUMP"
        else:
            assert result["swap_intent"] is None
            assert result["swap_clarification"]["output_mint"] == mint
            assert "已保留接收资产的 mint" in result["reply"]


def test_verified_concept_reply_uses_reviewed_official_fact_only():
    app_module = importlib.import_module("hello_agents.api.app")

    reply, fact_references = _noa_api_services_concepts._build_verified_concept_reply(
        "Solana 的 processed、confirmed、finalized 有什么区别？"
    )

    assert fact_references == ["solana.confirmation.levels"]
    assert "processed、confirmed、finalized" in reply
    assert "status.err" in reply
    assert "https://solana.com/developers/cookbook/transactions/confirmation" in reply
    assert "秒确认" not in reply
    assert "100%" not in reply

    decision_reply, _ = _noa_api_services_concepts._build_verified_concept_reply(
        "Given safe token approval flow, should I act now or wait for one more confirmation?"
    )
    assert decision_reply.startswith("**结论**")
    assert "先等待并查询状态更稳妥" in decision_reply


def test_concept_chat_fast_path_skips_wallet_memory_model_and_tools(tmp_path, monkeypatch):
    app_module = importlib.import_module("hello_agents.api.app")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "concept-fast-path.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_args, **_kwargs: None)

    _mock_flash(monkeypatch, app_module, {
        "Solana 的 processed、confirmed、finalized 有什么区别？": _flash_intent("concept_explanation"),
        "Solana 网络费机制是什么，怎样预留足够的 SOL？": _flash_intent(
            "concept_explanation", follow_up_topics=["fees"], focus_symbols=["SOL"],
            allow_deposit_guidance=False,
        ),
    })

    client = TestClient(app_module.create_app(), base_url="http://localhost:5173")
    user_id = _login(client)

    def unexpected_call(*_args, **_kwargs):
        raise AssertionError("concept fast path must not invoke wallet, memory, or the answer model")

    monkeypatch.setattr(_noa_api_context_budget, "prepare_session_context", unexpected_call)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", unexpected_call)
    monkeypatch.setattr(_noa_api_memory_service.MemoryService, "build_context", unexpected_call)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", unexpected_call)

    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={
            "message": "Solana 的 processed、confirmed、finalized 有什么区别？",
            "user_id": user_id,
        },
    ) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    assert result["intent"]["intent"] == "concept_explanation"
    assert result["intent"]["source"] == "llm"
    assert result["quick_actions"] == []
    assert result["swap_intent"] is None
    assert result["fact_references"] == ["solana.confirmation.levels"]
    assert result["analysis_steps"] == [
        "Flash 语义解析 · 识别意图与操作参数",
        "意图识别 · 协议机制说明",
        "官方事实库 · 核对适用范围与来源",
    ]
    assert "https://solana.com/developers/cookbook/transactions/confirmation" in result["reply"]
    assert result["context_usage"]["total_messages"] == 0

    with client.stream(
        "POST",
        "/trading/chat/stream",
        json={
            "message": "Solana 网络费机制是什么，怎样预留足够的 SOL？",
            "user_id": user_id,
        },
    ) as response:
        assert response.status_code == 200
        fee_events = [json.loads(line) for line in response.iter_lines() if line]

    fee_result = fee_events[-1]["response"]
    assert fee_result["intent"]["intent"] == "concept_explanation"
    assert fee_result["intent"]["source"] == "llm"
    assert fee_result["swap_intent"] is None
    assert fee_result["deposit_card"] is None
    assert [action["id"] for action in fee_result["quick_actions"]] == [
        "explain_fee_components",
        "portfolio",
    ]
    assert fee_result["quick_actions"][0]["kind"] == "message"
    assert "账户租金" in fee_result["quick_actions"][0]["message"]


def test_misclassified_token_comparison_bypasses_concept_dead_end(tmp_path, monkeypatch):
    from hello_agents.agents.tool_use_agent import ToolUseAgent
    from hello_agents.tools.registry import ToolRegistry
    from hello_agents.trading.agent import TradingAgent

    app_module = importlib.import_module("hello_agents.api.app")
    for name, value in {
        "USER_PROFILE_DB_PATH": str(tmp_path / "compare-reroute.db"),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173",
        "LLM_API_KEY": "test-key",
        "FOLLOW_UP_LLM_ENABLED": "0",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)

    _mock_flash(
        monkeypatch,
        app_module,
        {"帮我比较两个代币": _flash_intent("concept_explanation")},
    )

    class CompareReplyLLM:
        def invoke_message(self, _messages, **_kwargs):
            return SimpleNamespace(
                content="请告诉我想对比哪两个代币的名称或 Mint 地址。",
                tool_calls=[],
                reasoning_content="",
            )

        def invoke_with_tools(self, _messages, **_kwargs):
            return SimpleNamespace(
                content="请告诉我想对比哪两个代币的名称或 Mint 地址。",
                tool_calls=[],
                reasoning_content="",
            )

    seen_calls = []
    llm = CompareReplyLLM()
    engine = ToolUseAgent(llm, ToolRegistry(), max_turns=2, tool_timeout_seconds=1)

    def fake_assistant(**kwargs):
        seen_calls.append(kwargs)
        return TradingAgent(llm, allowed_tools=[], engine=engine)

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", fake_assistant)

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        user_id = _login(client)
        with client.stream(
            "POST",
            "/trading/chat/stream",
            json={"message": "帮我比较两个代币", "user_id": user_id},
        ) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    assert result["intent"]["intent"] == "risk_research"
    assert "事实库覆盖" not in result["reply"]
    assert "Mint 地址" in result["reply"]
    assert len(seen_calls) == 1
    assert seen_calls[0]["use_reasoning"] is True
    assert seen_calls[0]["intent"].intent == "risk_research"
