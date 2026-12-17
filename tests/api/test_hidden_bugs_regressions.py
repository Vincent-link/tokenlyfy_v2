"""Regression tests for hidden P0/P1/P2 audit bug fixes."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import threading
import base58
import httpx
from fastapi.testclient import TestClient
from nacl.signing import SigningKey
import pytest

import hello_agents.api.app as app_module
import hello_agents.api.chat_runtime as chat_runtime_module
import hello_agents.api.configuration as configuration_module
from hello_agents.api.rate_limit import SlidingWindowRateLimiter, allow_rate_limit
import hello_agents.api.services.wallet as wallet_service_module
from hello_agents.api.trading_storage import TradingStorage
from hello_agents.core.llm import NoaLLMClient
from hello_agents.infrastructure import http_client as http_client_module
from hello_agents.observability.metrics import METRICS, MetricsRegistry
from hello_agents.api.routers.solana_trading import _snake_swap_body
from hello_agents.solana_trading.jupiter import JupiterClient
from hello_agents.solana_trading.models import SwapOrderRequest
from hello_agents.solana_trading.semantic_validation import supported_dex_labels
import hello_agents.trading as trading_module
from hello_agents.trading.intent import IntentResult
from hello_agents.trading.output_policy_pipeline import LiveLineContractFilter
from hello_agents.utils.sqlite_security import prepare_sqlite_storage
from hello_agents.wallet import solana_fetcher


REPO_ROOT = Path(__file__).resolve().parents[2]


def _login(client: TestClient) -> str:
    signing_key = SigningKey.generate()
    address = base58.b58encode(bytes(signing_key.verify_key)).decode()
    nonce = client.post(
        "/wallet/auth/nonce",
        json={"address": address, "origin": "http://localhost:5173"},
        headers={"Origin": "http://localhost:5173"},
    ).json()
    sig = base58.b58encode(signing_key.sign(nonce["message"].encode()).signature).decode()
    resp = client.post(
        "/wallet/link",
        json={
            "connections": [{"chain_id": "solana", "address": address}],
            "message": nonce["message"],
            "signature": sig,
            "challenge_id": nonce["challenge_id"],
        },
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200
    client.headers.update({"Origin": "http://localhost:5173"})
    return resp.json()["user_id"]


def test_p0_compose_nginx_and_ci_hardening_invariants() -> None:
    compose_pg = (REPO_ROOT / "compose.postgres.yaml").read_text(encoding="utf-8")
    assert "/run/postgresql:rw,noexec,nosuid,nodev,size=16m,mode=1777" in compose_pg
    assert "API_PIDS_LIMIT:-1024" in compose_pg

    for nginx_file in ("deploy/nginx.conf", "deploy/nginx.https.conf.template"):
        text = (REPO_ROOT / nginx_file).read_text(encoding="utf-8")
        assert "location ^~ /api/metrics" in text
        assert text.index("location ^~ /api/metrics") < text.index("location /api/")

    ci_yml = (REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert r"\.env\.production" in ci_yml
    assert "rust-verifier:" in ci_yml
    assert 'REQUIRE_NATIVE_RUST: "1"' in ci_yml


def test_p0_stream_heartbeat_uses_message_field(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "hb.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_service_module, "_sync_wallet_profile", lambda *_a, **_k: None)
    monkeypatch.setattr(wallet_service_module, "_sync_wallet_snapshot_if_empty", lambda *_a, **_k: None)
    config = chat_runtime_module.ChatRuntimeConfig(deadline_seconds=2.0, heartbeat_seconds=0.05)
    monkeypatch.setattr(chat_runtime_module, "load_chat_runtime_config", lambda: config)
    monkeypatch.setattr(
        trading_module,
        "classify_trading_intent",
        lambda *_a, **_k: IntentResult("asset_discovery", "simple", False, 0.9, "hb", "rules"),
    )
    release = threading.Event()

    class SlowAssistant:
        class Inner:
            system_prompt = ""
            last_tool_results = []

        _agent = Inner()

        def run(self, _messages, *, cancel_check=None):
            release.wait(0.15)
            return "已完成查询。"

    monkeypatch.setattr(trading_module, "create_trading_assistant", lambda **_k: SlowAssistant())

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        uid = _login(client)
        with client.stream(
            "POST",
            "/trading/chat/stream",
            json={"message": "心跳测试", "user_id": uid},
        ) as resp:
            events = [json.loads(line) for line in resp.iter_lines() if line]
    heartbeats = [e for e in events if e.get("type") == "status" and "请稍候" in str(e.get("message") or "")]
    assert heartbeats, f"Expected heartbeat status event with 'message', got {events}"
    assert all("text" not in e and isinstance(e.get("message"), str) for e in heartbeats)


def test_p1_metrics_production_fail_closed_and_404_cardinality_bounded(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "metrics_prod.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TRUSTED_HOSTS", "testserver,localhost,127.0.0.1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "https://noa.test")
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", "https://noa.test")
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "1")
    monkeypatch.setenv("WALLET_AUTH_EXPOSE_BEARER_TOKEN", "0")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-production-metrics")
    monkeypatch.setenv("SOLANA_RPC_URL", "https://rpc.example.test")
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    monkeypatch.setenv("SOLANA_TRADE_PIPELINE_V2", "0")
    monkeypatch.setenv("SOLANA_PREPARE_ENABLED", "0")
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    monkeypatch.setenv("SOLANA_RECONCILE_ENABLED", "0")
    monkeypatch.delenv("METRICS_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: None)
    import hello_agents.solana_trading.rust_accelerator as rust_accelerator_module

    monkeypatch.setattr(rust_accelerator_module, "NATIVE_RUST_AVAILABLE", True)
    # Bypass Redis requirement for isolated unit test by injecting SlidingWindowRateLimiter
    import hello_agents.api.rate_limit as rate_limit_module

    monkeypatch.setattr(rate_limit_module, "create_rate_limiter", lambda: SlidingWindowRateLimiter())

    with TestClient(app_module.create_app()) as client:
        # Production without METRICS_AUTH_TOKEN must fail closed (404)
        assert client.get("/metrics").status_code == 404

        # Random 404 scanner URLs must collapse to __unmatched__
        for idx in range(25):
            assert client.get(f"/scanner-probe-unique-{idx}").status_code == 404

        monkeypatch.setenv("METRICS_AUTH_TOKEN", "prod-token-xyz")
        assert client.get("/metrics").status_code == 401
        ok = client.get("/metrics", headers={"Authorization": "Bearer prod-token-xyz"})
        assert ok.status_code == 200
        assert 'path="__unmatched__"' in ok.text
        assert "scanner-probe-unique-0" not in ok.text


def test_p1_metrics_registry_caps_cardinality_formats_ttft_and_tracks_rate_limits() -> None:
    reg = MetricsRegistry()
    for idx in range(300):
        a = chr(97 + (idx // 26))
        b = chr(97 + (idx % 26))
        reg.observe_http_request(method="GET", path=f"/route-{a}-{b}", status_code=200, duration_seconds=0.01)
    reg.observe_chat_ttft("live_stream", 0.42)
    reg.inc_rate_limit_rejection("chat-user")
    body = reg.render_prometheus()
    assert 'path="__other__"' in body
    assert "# TYPE noa_chat_ttft_seconds_sum counter" in body
    assert "# TYPE noa_chat_ttft_seconds_count counter" in body
    assert 'noa_rate_limit_rejected_total{bucket="chat-user"} 1' in body

    # allow_rate_limit automatically records low-cardinality bucket without leaking IP/user_id
    limiter = SlidingWindowRateLimiter()

    async def _run() -> None:
        assert await allow_rate_limit(limiter, "chat-ip:2001:db8::1", limit=1, window_seconds=60) is True
        assert await allow_rate_limit(limiter, "chat-ip:2001:db8::1", limit=1, window_seconds=60) is False

    asyncio.run(_run())
    global_metrics = METRICS.render_prometheus()
    assert 'noa_rate_limit_rejected_total{bucket="chat-ip"}' in global_metrics
    assert "2001:db8::1" not in global_metrics


def test_p1_solana_fetcher_raises_on_spl_rpc_failure_and_chunks_price_v3_at_50(monkeypatch) -> None:
    fetcher = solana_fetcher.SolanaBalanceFetcher("https://rpc.example")

    def failing_rpc(method, params):
        if method == "getTokenAccountsByOwner":
            raise RuntimeError("[WALLET_RPC_UNAVAILABLE] rate limited")
        return {"value": 0}

    monkeypatch.setattr(fetcher, "_rpc", failing_rpc)
    with pytest.raises(RuntimeError, match="WALLET_RPC_UNAVAILABLE"):
        fetcher._collect_spl_accounts("Wallet111111111111111111111111111111111111")

    seen_calls: list[tuple[str, int, dict]] = []

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"m0": {"usdPrice": 1.25}}

    def fake_get(url, *, params=None, headers=None, timeout=15):
        ids = (params or {}).get("ids", "").split(",")
        seen_calls.append((url, len(ids), dict(headers or {})))
        return FakeResp()

    monkeypatch.setenv("JUPITER_API_KEY", "jup-test-key")
    monkeypatch.delenv("JUPITER_PRICE_URL", raising=False)
    monkeypatch.setattr(solana_fetcher, "http_get", fake_get)
    mints = [f"m{i}" for i in range(120)]
    prices = solana_fetcher._jupiter_prices_usd(mints)
    assert prices["m0"] == 1.25
    assert [count for _, count, _ in seen_calls] == [50, 50, 20]
    assert all(url == "https://api.jup.ag/price/v3" for url, _, _ in seen_calls)
    assert all(hdr.get("x-api-key") == "jup-test-key" for _, _, hdr in seen_calls)


@pytest.mark.skipif(os.name != "posix", reason="POSIX only")
def test_p1_prepare_sqlite_storage_skips_open_on_existing_compliant_file(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "existing.db"
    prepare_sqlite_storage(str(db_path))

    def forbid_open(*_args, **_kwargs):
        raise AssertionError("prepare_sqlite_storage must not os.open existing compliant DB")

    monkeypatch.setattr(os, "open", forbid_open)
    assert prepare_sqlite_storage(str(db_path)) == str(db_path)


def test_p1_jupiter_client_rpc_in_flight_and_cancel_closes_recovered_client(monkeypatch) -> None:
    monkeypatch.setenv("SOLANA_RPC_URL", "https://rpc.example")

    async def _run() -> None:
        client = JupiterClient(api_key="test")
        try:
            observed_in_flight: list[int] = []

            class FakeRpcResponse:
                is_error = False
                status_code = 200
                text = "{}"

                def json(self):
                    return {"result": {"value": 1}}

            async def fake_post(*_args, **_kwargs):
                observed_in_flight.append(client._client_in_flight.get(id(client._client), 0))
                return FakeRpcResponse()

            client._client.post = fake_post  # type: ignore[method-assign]
            await client._rpc("getBalance", ["wallet"])
            assert observed_in_flight == [1]
            assert client._client_in_flight == {}

            # Cancel during recovered retry must still close recovered_client
            closed_recovered = []

            class CancellingClient:
                async def request(self, *_args, **_kwargs):
                    raise asyncio.CancelledError()

                async def aclose(self):
                    closed_recovered.append(True)

            async def failing_request(*_args, **_kwargs):
                raise httpx.ConnectError("socket dropped")

            client._client.request = failing_request  # type: ignore[method-assign]
            client._new_http_client = lambda: CancellingClient()  # type: ignore[method-assign,assignment]
            with pytest.raises(asyncio.CancelledError):
                await client._request("GET", "https://api.jup.ag/test", retry_read_once=True)
            assert closed_recovered == [True]
        finally:
            await client.aclose()

    asyncio.run(_run())


def test_p2_live_line_filter_handles_split_crlf_and_trailing_spaces() -> None:
    flt = LiveLineContractFilter(
        has_swap_card=False,
        allow_deposit_guidance=False,
        allow_trade_guidance=False,
    )
    assert flt.push("第一行\r") == ""
    assert flt.push("\n第二行\n") == "第一行\n第二行"
    assert flt.emitted_text == "第一行\n第二行"

    # Line with trailing space disables live emission to stay prefix-consistent with .strip()
    flt2 = LiveLineContractFilter(
        has_swap_card=False,
        allow_deposit_guidance=False,
        allow_trade_guidance=False,
    )
    assert flt2.push("末尾空格   \n正常行\n") == ""
    assert flt2.disabled is True


def test_p2_llm_error_mapping_provider_normalization_and_kwargs(monkeypatch) -> None:
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert "服务服务" not in configuration_module._friendly_llm_error(RuntimeError("boom"))
    assert "API Key 无效或已过期" in configuration_module._friendly_llm_error(
        RuntimeError("LLM调用失败: authentication failed")
    )
    assert "配额不足" in configuration_module._friendly_llm_error(
        RuntimeError("LLM调用失败: quota or rate limit")
    )

    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-dash-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    llm_auto = NoaLLMClient(provider="auto", model="qwen-plus", extra_body={"enable_thinking": False})
    try:
        assert llm_auto.provider == "qwen"
        req = llm_auto._build_request([{"role": "user", "content": "hi"}])
        assert req["extra_body"] == {"enable_thinking": False}
    finally:
        llm_auto.close()

    llm_upper = NoaLLMClient(provider="Qwen", model="qwen-plus")  # type: ignore[arg-type]
    try:
        assert llm_upper.provider == "qwen"
    finally:
        llm_upper.close()


def test_p2_slippage_zero_non_dict_json_and_sqlite_wildcard_escape(monkeypatch, tmp_path) -> None:
    # slippageBps=0 must not be swallowed by falsy `or`
    parsed = _snake_swap_body(
        {
            "inputMint": "So11111111111111111111111111111111111111112",
            "outputMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
            "amount": "1000000",
            "slippageBps": 0,
        }
    )
    assert parsed["slippage_bps"] == 0
    with pytest.raises(Exception):
        SwapOrderRequest.model_validate(parsed)

    # SQLite forget_memories escapes % and _
    storage = TradingStorage(str(tmp_path / "mem.db"), migrate_json=False)
    try:
        storage.upsert_memory(
            memory_id="m1",
            owner_id="u1",
            namespace="trading",
            memory_type="preference",
            content="Keep 1% slippage",
            asset_symbol="SOL",
        )
        storage.upsert_memory(
            memory_id="m2",
            owner_id="u1",
            namespace="trading",
            memory_type="preference",
            content="Prefer USDC pairs",
            asset_symbol="USDC",
        )
        # Literal "%" only matches m1 ("1%"), never wipes m2
        assert storage.forget_memories("u1", query="%") == 1
        remaining = storage.list_memories("u1")
        assert [row["id"] for row in remaining] == ["m2"]
    finally:
        storage.close()

    # Non-dict JSON returns 400 (never 500) on auth, memory, trade-status, and swap endpoints
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "nondict.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", "http://localhost:5173")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(configuration_module, "_probe_llm_api_key", lambda: None)
    monkeypatch.setattr(wallet_service_module, "_sync_wallet_profile", lambda *_a, **_k: None)

    with TestClient(app_module.create_app(), base_url="http://localhost:5173") as client:
        assert client.post("/wallet/auth/nonce", json=["not-a-dict"]).status_code == 400
        assert client.post("/wallet/link", json=["not-a-dict"]).status_code == 400
        _login(client)
        assert client.post("/trading/chat/trade-status", json=["not-a-dict"]).status_code == 400
        assert client.post("/memory", json=["not-a-dict"]).status_code == 400
        assert client.post("/memory/forget", json=["not-a-dict"]).status_code == 400
        assert client.post("/memory/proposal-dismiss", json=["not-a-dict"]).status_code == 400
        assert client.patch("/memory/m1", json=["not-a-dict"]).status_code == 400
        assert client.post("/trading/solana/swap/preview", json=["not-a-dict"]).status_code == 400
        assert client.post("/trading/solana/swap/execute", json=["not-a-dict"]).status_code == 400


def test_p2_extended_dex_labels_and_http_client_loop_safety(monkeypatch) -> None:
    monkeypatch.setenv("SOLANA_EXTENDED_DEX_VARIANTS", "0")
    base = supported_dex_labels()
    assert "Raydium" not in base
    monkeypatch.setenv("SOLANA_EXTENDED_DEX_VARIANTS", "1")
    ext = supported_dex_labels()
    assert "Raydium" in ext and "Pump.fun Amm" in ext

    async def _verify_jupiter_toggle() -> None:
        client = JupiterClient(api_key="test")
        try:
            async def fake_request(_method, _url, **_kwargs):
                return {
                    "p1": "Whirlpool",
                    "p2": "Raydium",
                    "p3": "UnknownDex",
                }

            client._request = fake_request  # type: ignore[method-assign]
            monkeypatch.setenv("SOLANA_EXTENDED_DEX_VARIANTS", "0")
            excluded_base = await client._unsupported_dexes()
            assert "Raydium" in excluded_base and "UnknownDex" in excluded_base

            monkeypatch.setenv("SOLANA_EXTENDED_DEX_VARIANTS", "1")
            excluded_ext = await client._unsupported_dexes()
            assert "Raydium" not in excluded_ext and "UnknownDex" in excluded_ext
        finally:
            await client.aclose()

    asyncio.run(_verify_jupiter_toggle())

    # get_async_http_client binds safely across distinct event loops and disables redirects by default
    async def _get_id() -> tuple[int, bool]:
        c = http_client_module.get_async_http_client()
        return id(c), c.follow_redirects

    id1, redir1 = asyncio.run(_get_id())
    id2, redir2 = asyncio.run(_get_id())
    assert id1 != id2
    assert redir1 is False and redir2 is False
    asyncio.run(http_client_module.aclose_http_clients())
