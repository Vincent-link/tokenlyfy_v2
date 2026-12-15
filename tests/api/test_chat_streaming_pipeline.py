"""Tests for Phase 2 chat streaming pipeline: true live streaming, pre-LLM
deterministic short-circuiting, honest stream_mode telemetry, and TTFT metrics.
"""

from __future__ import annotations

import importlib
import json
import threading
from types import SimpleNamespace

import base58
from fastapi.testclient import TestClient
from nacl.signing import SigningKey
import pytest

from hello_agents.agents.tool_use_agent import ToolUseAgent
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.services.wallet as _noa_api_services_wallet
from hello_agents.observability.metrics import METRICS
from hello_agents.tools.registry import ToolRegistry
import hello_agents.trading as _noa_trading
from hello_agents.trading.agent import TradingAgent
from hello_agents.trading.intent import IntentResult
from hello_agents.trading.output_policy_pipeline import (
    LiveLineContractFilter,
    apply_output_policies,
    resolve_deterministic_tool_reply,
)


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


def _configure_test_env(tmp_path, monkeypatch, name: str):
    app_module = importlib.import_module("hello_agents.api.app")
    for key, value in {
        "USER_PROFILE_DB_PATH": str(tmp_path / f"{name}.db"),
        "USER_PROFILE_SKIP_JSON_MIGRATE": "1",
        "PRICE_ALERT_MONITOR_ENABLED": "0",
        "TRADING_CORS_ORIGINS": "http://localhost:5173",
        "LLM_API_KEY": "test-key",
        "FOLLOW_UP_LLM_ENABLED": "0",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(_noa_api_services_wallet, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(
        _noa_api_services_wallet, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None
    )
    return app_module


@pytest.mark.parametrize("stream", [False, True])
def test_deterministic_tool_short_circuit_skips_second_llm_call(tmp_path, monkeypatch, stream):
    app_module = _configure_test_env(tmp_path, monkeypatch, f"short-circuit-{stream}")
    mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
    question = (
        f"请帮我核对 {mint} 的 mint_authority（增发）和 freeze_authority（冻结）状态，"
        "并解释这能否证明普通账户级授权 delegate 已关闭？"
    )
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_a, **_k: IntentResult("token_detail", "simple", False, 0.95, "test", "rules"),
    )

    class OneShotToolLLM:
        def __init__(self) -> None:
            self.calls = 0

        def invoke_with_tools(self, _messages, **_kwargs):
            self.calls += 1
            if self.calls > 1:
                raise AssertionError("deterministic short-circuit must skip the synthesis LLM call")
            return SimpleNamespace(
                content="",
                reasoning_content="",
                tool_calls=[
                    SimpleNamespace(
                        id="call_auth_1",
                        type="function",
                        function=SimpleNamespace(
                            name="inspect_solana_token_risk",
                            arguments=json.dumps({"input": mint}),
                        ),
                    )
                ],
            )

        def invoke_with_tools_stream(self, messages, **kwargs):
            return self.invoke_with_tools(messages, **kwargs)

    llm = OneShotToolLLM()
    registry = ToolRegistry()
    inspect_payload = json.dumps(
        {
            "ok": True,
            "resolution": {"query": mint, "method": "exact_mint", "candidate_count": 1},
            "token": {
                "symbol": "JUP",
                "mint": mint,
                "verified": True,
                "mint_authority_disabled": True,
                "freeze_authority_disabled": True,
            },
            "technical_check": {"score": 88, "level": "low"},
        },
        ensure_ascii=False,
    )
    registry.register_function("inspect_solana_token_risk", "Inspect token", lambda _input: inspect_payload)
    engine = ToolUseAgent(llm, registry, max_turns=3, tool_timeout_seconds=2)
    assistant = TradingAgent(llm, allowed_tools=[], engine=engine)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kw: assistant)

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        endpoint = "/trading/chat/stream" if stream else "/trading/chat"
        response = client.post(endpoint, json={"message": question, "user_id": uid})
        assert response.status_code == 200
        if stream:
            events = [json.loads(line) for line in response.iter_lines() if line]
            result = events[-1]["response"]
            streamed = "".join(e["delta"] for e in events if e["type"] == "answer_delta")
            assert streamed == result["reply"]
        else:
            result = response.json()

        assert llm.calls == 1
        assert result["stream_mode"] == "deterministic_shortcut"
        assert result["delivery_mode"] == "deterministic_shortcut"
        assert mint in result["reply"]
        assert "delegate" in result["reply"].lower() or "账户级" in result["reply"]
        metrics_text = METRICS.render_prometheus()
        assert 'noa_chat_ttft_seconds_count{stream_mode="deterministic_shortcut"}' in metrics_text


def test_live_line_streaming_emits_deltas_before_generation_completes(tmp_path, monkeypatch):
    app_module = _configure_test_env(tmp_path, monkeypatch, "live-stream")
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_a, **_k: IntentResult("general_qa", "simple", False, 0.95, "test", "rules"),
    )

    line1_sent_before_line2 = threading.Event()
    observed_delta_times: list[str] = []

    class StreamingPlainLLM:
        def invoke_message_stream(self, _messages, *, on_content, **_kwargs):
            line1 = "第一段：这是实时流式输出的安全说明。\n"
            line2 = "第二段：这部分在第一段之后才生成。"
            for ch in line1:
                on_content(ch)
            # By this point, line1 (terminated by \n) must already have been
            # dispatched to the live stream before line2 starts streaming.
            line1_sent_before_line2.set()
            for ch in line2:
                on_content(ch)
            return SimpleNamespace(content=line1 + line2, reasoning_content="")

        def invoke_message(self, _messages, **_kwargs):
            return SimpleNamespace(content="fallback", reasoning_content="")

    llm = StreamingPlainLLM()
    engine = ToolUseAgent(llm, tool_registry=None, max_turns=1)
    assistant = TradingAgent(llm, allowed_tools=[], engine=engine)
    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kw: assistant)

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        with client.stream(
            "POST",
            "/trading/chat/stream",
            json={"message": "介绍一下你的能力边界", "user_id": uid},
        ) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]

    assert line1_sent_before_line2.is_set()
    result = events[-1]["response"]
    assert result["stream_mode"] == "provider_native"
    assert result["delivery_mode"] == "live_stream"
    deltas = [e["delta"] for e in events if e["type"] == "answer_delta"]
    assert len(deltas) >= 2
    assert "".join(deltas) == result["reply"]

    # First answer_delta must arrive BEFORE the final post-validation status event!
    first_delta_idx = next(i for i, e in enumerate(events) if e["type"] == "answer_delta")
    verify_status_idx = next(
        i
        for i, e in enumerate(events)
        if e["type"] == "status" and "结果校验" in e.get("message", "")
    )
    assert first_delta_idx < verify_status_idx
    assert deltas[0] == "第一段：这是实时流式输出的安全说明。"
    observed_delta_times.extend(deltas)
    assert len(observed_delta_times) == len(deltas)

    metrics_text = METRICS.render_prometheus()
    assert 'noa_chat_ttft_seconds_count{stream_mode="live_stream"}' in metrics_text


def test_buffered_verified_stream_mode_when_policy_rewrites_output(tmp_path, monkeypatch):
    app_module = _configure_test_env(tmp_path, monkeypatch, "buffered-verified")
    monkeypatch.setattr(
        _noa_trading,
        "classify_trading_intent",
        lambda *_a, **_k: IntentResult("portfolio_analysis", "complex", True, 0.95, "test", "rules"),
    )

    class RewrittenAssistant:
        _agent = SimpleNamespace(system_prompt="", last_tool_results=[])

        def run_stream(self, _messages, *, on_token, **_kwargs):
            raw = (
                "按当前价约 $1.00 等值 SOL（实际到账以对话内报价为准）。\n\n"
                "请点击报价气泡里的「查看报价」，确认后再签名。"
            )
            on_token(raw)
            return raw

    monkeypatch.setattr(_noa_trading, "create_trading_assistant", lambda **_kw: RewrittenAssistant())
    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        with client.stream(
            "POST",
            "/trading/chat/stream",
            json={"message": "看一下我的持仓盈亏", "user_id": uid},
        ) as response:
            assert response.status_code == 200
            events = [json.loads(line) for line in response.iter_lines() if line]

    result = events[-1]["response"]
    streamed = "".join(e["delta"] for e in events if e["type"] == "answer_delta")
    assert result["stream_mode"] == "provider_native"
    assert result["delivery_mode"] == "buffered_verified"
    assert streamed == result["reply"]
    assert "报价气泡" not in streamed
    assert "仅为估算，不是可执行报价" in streamed
    metrics_text = METRICS.render_prometheus()
    assert 'noa_chat_ttft_seconds_count{stream_mode="buffered_verified"}' in metrics_text


@pytest.mark.parametrize(
    "raw_text",
    [
        "\n\n第一行正常说明。\n\n第二行正常说明。\n  - 缩进列表项\n第三行结尾。",
        "第一行正常说明。\n\n请点击报价气泡里的「查看报价」，确认后再签名。",
        "正常说明。\n\n**下一步你可以：**\n- 刷新余额",
        "说明行。\n1. 网络费约 0.000005 SOL\n请点击报价气泡确认。",
    ],
)
def test_live_line_filter_always_remains_exact_prefix_of_post_policy_reply(raw_text: str):
    filt = LiveLineContractFilter(
        has_swap_card=False,
        allow_deposit_guidance=False,
        allow_trade_guidance=False,
    )
    emitted = []
    for i in range(0, len(raw_text), 5):
        out = filt.push(raw_text[i : i + 5])
        if out:
            emitted.append(out)
    assert "".join(emitted) == filt.emitted_text

    policy_result = apply_output_policies(
        reply_raw=raw_text,
        message="常规咨询",
        tool_results=[],
        structured_recommendation=None,
        has_swap_card=False,
        allow_deposit_guidance=False,
        allow_trade_guidance=False,
    )
    assert policy_result.reply.startswith(filt.emitted_text)
    assert resolve_deterministic_tool_reply("常规咨询", []) is None
