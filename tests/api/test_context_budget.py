from __future__ import annotations

import asyncio
from types import SimpleNamespace

from hello_agents.api import context_budget as context_budget_module
from hello_agents.api.services import chat as chat_service_module
from hello_agents.trading.intent import IntentResult


def test_resolve_context_window_does_not_match_mini_inside_gemini(monkeypatch):
    for var in (
        "TRADING_CONTEXT_WINDOW",
        "TRADING_SMALL_CONTEXT_WINDOW",
        "TRADING_DEFAULT_CONTEXT_WINDOW",
        "TRADING_LARGE_CONTEXT_WINDOW",
        "TRADING_GEMINI_CONTEXT_WINDOW",
    ):
        monkeypatch.delenv(var, raising=False)

    for model in (
        "gemini-3.8-flash",
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-pro-latest",
        "models/gemini-4-neon",
    ):
        assert context_budget_module.resolve_context_window(model) == 131_072

    for small_model in ("gemini-3.5-flash-lite", "gpt-4o-mini", "o3-mini", "gpt-4.1-nano"):
        assert context_budget_module.resolve_context_window(small_model) == 32_768

    monkeypatch.setenv("TRADING_GEMINI_CONTEXT_WINDOW", "262144")
    assert context_budget_module.resolve_context_window("gemini-4-neon") == 262_144


def test_chat_service_passes_reasoning_model_id_to_context_budget(monkeypatch):
    captured = {}

    class FakeStorage:
        def list_messages(self, _session_id, **_kwargs):
            return []

    class FakeProfileStore:
        def get(self, _user_id):
            return None

    class FakeMemoryService:
        def handle_command(self, *_a, **_k):
            return {"handled": False}

        def build_context(self, *_a, **_k):
            return {}

        def propose_from_message(self, *_a, **_k):
            return None

    class FakeServices:
        storage = FakeStorage()
        profile_store = FakeProfileStore()
        memory_service = FakeMemoryService()
        solana_trading = SimpleNamespace()

        def record_llm_runtime_success(self):
            pass

        def record_llm_runtime_failure(self, _exc):
            pass

    def fake_prepare_session_context(_storage, _session_id, *, model_id=None):
        captured["model_id"] = model_id
        return {
            "messages": [],
            "summary": "",
            "budget": {"long_term_memory": 4096},
        }

    async def fake_run_agent_chat(**_kwargs):
        return {"ok": True, "reply": "ok"}

    monkeypatch.setenv("LLM_FAST_MODEL_ID", "gemini-3.8-flash")
    monkeypatch.setenv("LLM_REASONING_MODEL_ID", "gemini-4-neon")
    monkeypatch.setattr(
        chat_service_module.trading_module,
        "classify_trading_intent",
        lambda *_a, **_k: IntentResult(
            "portfolio_analysis", "complex", True, 0.95, "reasoning", "llm", {}
        ),
    )
    monkeypatch.setattr(
        chat_service_module.context_budget_module,
        "prepare_session_context",
        fake_prepare_session_context,
    )
    monkeypatch.setattr(
        chat_service_module.wallet_service,
        "_sync_wallet_snapshot_if_empty",
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(chat_service_module, "run_agent_chat", fake_run_agent_chat)

    executor = chat_service_module.build(FakeServices())  # type: ignore[arg-type]
    result = asyncio.run(executor(user_id="u1", message="分析持仓", session_id="s1"))
    assert result["ok"] is True
    assert captured["model_id"] == "gemini-4-neon"
