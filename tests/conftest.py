"""Offline tests must not spend a developer's configured Flash API key."""

import pytest


@pytest.fixture(autouse=True)
def disable_live_follow_up_selector(monkeypatch):
    # Selector unit tests explicitly opt in with a mocked provider. Real provider
    # smoke checks are run separately, never by the ordinary test suite.
    monkeypatch.setenv("FOLLOW_UP_LLM_ENABLED", "0")
    monkeypatch.setenv("TRADING_INTENT_LLM", "0")
    monkeypatch.setenv("PORTFOLIO_HISTORICAL_PRICES_ENABLED", "0")
