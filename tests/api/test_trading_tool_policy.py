from __future__ import annotations

import pytest

from hello_agents.trading import create_trading_assistant, get_intent_tool_policy
from hello_agents.trading.intent import (
    INTENT_ALLOCATION,
    INTENT_ASSET_DISCOVERY,
    INTENT_BALANCE,
    INTENT_CONCEPT,
    INTENT_GENERAL,
    INTENT_RISK,
    INTENT_TOKEN_DETAIL,
    IntentResult,
)


class _FakeLLM:
    model = "fake-model"
    provider = "custom"


def _intent(name: str) -> IntentResult:
    return IntentResult(
        intent=name,
        complexity="simple",
        use_reasoning=False,
        confidence=1,
        reason="test",
        source="rules",
    )


@pytest.mark.parametrize(
    ("intent_name", "expected_tools", "budget"),
    [
        (INTENT_CONCEPT, set(), 0),
        (INTENT_GENERAL, set(), 0),
        (INTENT_BALANCE, {"get_balance"}, 1),
        (INTENT_TOKEN_DETAIL, {"inspect_solana_token_risk"}, 1),
        (
            INTENT_RISK,
            {"inspect_solana_token_risk", "compare_solana_tokens"},
            1,
        ),
        (
            INTENT_ASSET_DISCOVERY,
            {"discover_solana_assets", "compare_solana_tokens"},
            2,
        ),
        (
            INTENT_ALLOCATION,
            {"get_balance", "discover_solana_assets", "compare_solana_tokens"},
            3,
        ),
    ],
)
def test_classified_intent_gets_hard_tool_allowlist(intent_name, expected_tools, budget):
    assistant = create_trading_assistant(llm=_FakeLLM(), intent=_intent(intent_name))

    names = {
        schema["function"]["name"]
        for schema in assistant.tool_registry.get_tool_schemas_openai()
    }
    assert names == expected_tools
    assert assistant._agent.max_tool_calls == budget
    assert assistant._agent.max_turns <= max(1, budget + 1)


def test_direct_unclassified_library_use_preserves_legacy_tool_set():
    assistant = create_trading_assistant(llm=_FakeLLM())
    names = {
        schema["function"]["name"]
        for schema in assistant.tool_registry.get_tool_schemas_openai()
    }

    assert names == {
        "get_balance",
        "discover_solana_assets",
        "inspect_solana_token_risk",
        "compare_solana_tokens",
        "preview_tx",
    }
    assert assistant._agent.max_tool_calls is None


def test_policy_none_is_explicitly_unrestricted_for_backwards_compatibility():
    assert get_intent_tool_policy(None) == (None, None)
