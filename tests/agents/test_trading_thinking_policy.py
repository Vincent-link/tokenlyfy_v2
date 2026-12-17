"""Tests for explicit per-provider thinking mode parameters in TradingAgent."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from hello_agents.trading.agent import TradingAgent, _provider_thinking_kwargs


class _CapturingEngine:
    def __init__(self) -> None:
        self.system_prompt = ""
        self.last_tool_results: list[dict[str, str]] = []
        self.calls: list[dict] = []

    def run(self, messages, **kwargs):
        self.calls.append({"method": "run", "messages": messages, "kwargs": kwargs})
        return "ok"

    def run_stream(self, messages, **kwargs):
        self.calls.append({"method": "run_stream", "messages": messages, "kwargs": kwargs})
        return "ok"


@pytest.mark.parametrize("method", ["run", "run_stream"])
def test_qwen_fast_disables_thinking_and_reasoning_enables_with_budget(monkeypatch, method):
    monkeypatch.delenv("LLM_QWEN_THINKING_BUDGET", raising=False)
    qwen_fast = SimpleNamespace(
        provider="qwen",
        model="qwen3.7-flash",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    engine_fast = _CapturingEngine()
    agent_fast = TradingAgent(qwen_fast, enable_thinking=False, engine=engine_fast)
    getattr(agent_fast, method)([{"role": "user", "content": "hi"}])
    assert engine_fast.calls[0]["kwargs"]["extra_body"] == {"enable_thinking": False}

    qwen_plus = SimpleNamespace(
        provider="qwen",
        model="qwen3.7-plus",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    engine_plus = _CapturingEngine()
    agent_plus = TradingAgent(qwen_plus, enable_thinking=True, engine=engine_plus)
    getattr(agent_plus, method)([{"role": "user", "content": "analyze"}])
    assert engine_plus.calls[0]["kwargs"]["extra_body"] == {
        "enable_thinking": True,
        "thinking_budget": 4096,
    }


def test_qwen_thinking_budget_env_override_and_zero(monkeypatch):
    qwen = SimpleNamespace(provider="qwen", model="qwen3.7-plus", base_url="")

    monkeypatch.setenv("LLM_QWEN_THINKING_BUDGET", "2048")
    assert _provider_thinking_kwargs(qwen, enable_thinking=True) == {
        "extra_body": {"enable_thinking": True, "thinking_budget": 2048}
    }

    monkeypatch.setenv("LLM_QWEN_THINKING_BUDGET", "0")
    assert _provider_thinking_kwargs(qwen, enable_thinking=True) == {
        "extra_body": {"enable_thinking": True}
    }


def test_deepseek_and_non_matching_providers_preserved():
    deepseek = SimpleNamespace(provider="deepseek", model="deepseek-v4-pro", base_url="")
    assert _provider_thinking_kwargs(deepseek, enable_thinking=True) == {
        "extra_body": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}
    }
    assert _provider_thinking_kwargs(deepseek, enable_thinking=False) == {}

    openai_llm = SimpleNamespace(provider="openai", model="gpt-4o", base_url="https://api.openai.com/v1")
    assert _provider_thinking_kwargs(openai_llm, enable_thinking=False) == {}
    assert _provider_thinking_kwargs(openai_llm, enable_thinking=True) == {}

    # MagicMock must never crash or match Qwen/DeepSeek accidentally
    assert _provider_thinking_kwargs(MagicMock(), enable_thinking=True) == {}


def test_explicit_caller_extra_body_is_not_overwritten():
    qwen = SimpleNamespace(provider="qwen", model="qwen3.7-flash", base_url="")
    engine = _CapturingEngine()
    agent = TradingAgent(qwen, enable_thinking=False, engine=engine)
    agent.run([{"role": "user", "content": "hi"}], extra_body={"custom": 1})
    assert engine.calls[0]["kwargs"]["extra_body"] == {"custom": 1}


def test_gemini_thinking_effort_mapping():
    gemini_llm = SimpleNamespace(
        provider="custom",
        model="gemini-3.8-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    assert _provider_thinking_kwargs(gemini_llm, enable_thinking=False) == {
        "reasoning_effort": "low"
    }
    assert _provider_thinking_kwargs(gemini_llm, enable_thinking=True) == {
        "reasoning_effort": "high"
    }

    engine = _CapturingEngine()
    agent = TradingAgent(gemini_llm, enable_thinking=False, engine=engine)
    agent.run([{"role": "user", "content": "hi"}])
    assert engine.calls[0]["kwargs"]["reasoning_effort"] == "low"

    agent.run([{"role": "user", "content": "hi"}], reasoning_effort="medium")
    assert engine.calls[1]["kwargs"]["reasoning_effort"] == "medium"


@pytest.mark.parametrize(
    ("model", "enable", "expected"),
    [
        ("gemini-2.5-flash", False, "none"),
        ("gemini-2.5-flash", True, "high"),
        ("gemini-3.5-flash-lite", False, "minimal"),
        ("gemini-3.6-flash", False, "minimal"),
        ("gemini-3.8-flash", False, "low"),
        ("gemini-4-hydrogen", False, "low"),
        ("gemini-4-neon", False, "low"),
        ("models/gemini-4-carbon", False, "low"),
        ("models/gemini-4-carbon", True, "high"),
    ],
)
def test_gemini_model_family_reasoning_effort_mapping(model, enable, expected):
    llm = SimpleNamespace(
        provider="gemini",
        model=model,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    assert _provider_thinking_kwargs(llm, enable_thinking=enable) == {
        "reasoning_effort": expected
    }
