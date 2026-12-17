from __future__ import annotations

import asyncio
import importlib

from fastapi.testclient import TestClient

import hello_agents.api.configuration as _noa_api_configuration
from hello_agents.api.chat_ui.intents import (
    _swap_draft_from_message,
    classify_swap_follow_up,
    parse_solana_swap_intent,
    resolve_chat_price_alert,
)
from hello_agents.api.engine_events import PublicEngineTrace
from hello_agents.api.i18n import (
    _MESSAGES,
    bind_locale,
    get_locale,
    normalize_locale,
    parse_accept_language,
    reset_locale,
    t,
)
from hello_agents.solana_trading.constants import SOL_MINT

ORIGIN = "http://localhost:5173"


def _create_app(monkeypatch, tmp_path):
    app_module = importlib.import_module("hello_agents.api.app")
    db_path = tmp_path / "i18n-endpoint.db"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(db_path))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("TRADING_CORS_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("WALLET_AUTH_COOKIE_SECURE", "0")
    monkeypatch.setenv("TRADING_DEV_AUTH_BYPASS_SIGNATURE", "0")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setenv("RECOMMENDED_PROMPTS_LLM_ENABLED", "0")
    monkeypatch.setenv("LLM_API_KEY", "your-api-key-here")
    monkeypatch.delenv("RATE_LIMIT_REDIS_URL", raising=False)
    monkeypatch.setattr(_noa_api_configuration, "_probe_llm_api_key", lambda: None)
    return app_module.create_app()


def test_i18n_catalog_parity_and_locale_parsing():
    assert set(_MESSAGES["zh"]) == set(_MESSAGES["en"])
    assert normalize_locale(None) == "zh"
    assert normalize_locale("en-US") == "en"
    assert normalize_locale("zh-CN") == "zh"

    assert parse_accept_language(None) == "zh"
    assert parse_accept_language("en-US,en;q=0.9") == "en"
    assert parse_accept_language("fr-FR,zh-CN;q=0.8,en;q=0.5") == "zh"
    assert parse_accept_language("en;q=0,zh;q=0.5") == "zh"
    assert parse_accept_language("fr-FR;q=0.9,en-GB;q=0.7,zh;q=0.7") == "en"
    assert parse_accept_language("en;q=not-a-number,zh;q=0.5") == "zh"

    assert t("error.rate_limited") == "请求过于频繁，请稍后重试"
    assert t("error.rate_limited", locale="en") == "Too many requests. Please try again later."
    assert t("missing.i18n.key", locale="en") == "missing.i18n.key"


def test_contextvar_locale_isolated_and_propagates_to_thread():
    async def _run():
        assert get_locale() == "zh"
        locale, token = bind_locale("en")
        try:
            assert locale == "en"
            assert await asyncio.to_thread(get_locale) == "en"
            assert await asyncio.to_thread(t, "error.session_not_found") == "Session not found."
        finally:
            reset_locale(token)
        assert get_locale() == "zh"

    asyncio.run(_run())


def test_engine_trace_and_bilingual_chat_ui_patterns():
    trace = PublicEngineTrace()
    run_id = "a" * 32
    assert trace.record({"type": "run_started", "run_id": run_id, "sequence": 1})
    assert trace.record(
        {
            "type": "tool_completed",
            "run_id": run_id,
            "sequence": 2,
            "tool_name": "get_balance",
            "call_id": "call-1",
            "status": "success",
            "elapsed_ms": 1200,
        }
    )
    assert trace.summary_lines(locale="en") == ["Wallet Balance Tool · Completed (1.2s)"]
    assert trace.merge_steps(
        ["Session Context", "钱包余额工具 · 读取数据", "Result Verification"],
        locale="en",
    ) == [
        "Session Context",
        "Wallet Balance Tool · Completed (1.2s)",
        "Result Verification",
    ]

    assert classify_swap_follow_up("get quote") == "quote"
    assert classify_swap_follow_up("confirm swap") == "confirm"
    assert classify_swap_follow_up("cancel") == "cancel"
    assert classify_swap_follow_up("buy more SOL") == "repeat"
    assert classify_swap_follow_up("Don't forget to check SOL") is None

    alert = resolve_chat_price_alert(
        "alert me when SOL drops below $150",
        asset_refs=[{"symbol": "SOL", "mint": SOL_MINT}],
    )
    assert alert == {
        "action": "price_alert",
        "chain": "solana",
        "symbol": "SOL",
        "mint": SOL_MINT,
        "direction": "below",
        "threshold_usd": 150.0,
        "one_shot": True,
    }

    assert parse_solana_swap_intent("swap 0.5 SOL to USDC")["input_symbol"] == "SOL"
    assert _swap_draft_from_message("swap all my SOL to USDC") == {
        "amount": "__ALL__",
        "input_symbol": "SOL",
        "output_symbol": "USDC",
    }


def test_http_accept_language_middleware_and_reset(monkeypatch, tmp_path):
    app = _create_app(monkeypatch, tmp_path)
    client = TestClient(app, base_url=ORIGIN)

    default_memory = client.get("/memory")
    assert default_memory.status_code == 401
    assert default_memory.json()["code"] == "AUTH_REQUIRED"
    assert default_memory.json()["error"] == "缺少登录凭证，请先使用 Solana 钱包签名登录"

    english_memory = client.get("/memory", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert english_memory.status_code == 401
    assert english_memory.json()["code"] == "AUTH_REQUIRED"
    assert english_memory.json()["error"] == "Authentication required. Please sign in with your Solana wallet."

    prompts_en = client.get("/prompts/recommended", headers={"Accept-Language": "en"})
    assert prompts_en.status_code == 200
    assert any(
        row["text"].isascii()
        for row in prompts_en.json()["prompts"]
    )

    prompts_zh_override = client.get(
        "/prompts/recommended",
        params={"locale": "zh"},
        headers={"Accept-Language": "en"},
    )
    assert prompts_zh_override.status_code == 200
    assert any(
        any("\u4e00" <= ch <= "\u9fff" for ch in row["text"])
        for row in prompts_zh_override.json()["prompts"]
    )

    reset_memory = client.get("/memory")
    assert reset_memory.status_code == 401
    assert reset_memory.json()["error"] == "缺少登录凭证，请先使用 Solana 钱包签名登录"
