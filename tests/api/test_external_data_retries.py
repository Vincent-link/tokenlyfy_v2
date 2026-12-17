from __future__ import annotations

import httpx
import pytest

from hello_agents.trading.prompts import TRADING_SYSTEM_PROMPT
from hello_agents.trading.tools.solana_assets import (
    DiscoverSolanaAssetsTool,
    clear_solana_asset_cache,
)
from hello_agents.wallet.solana_fetcher import SolanaBalanceFetcher


class _RpcResponse:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {"jsonrpc": "2.0", "id": 1, "result": {"value": 123}}


class _JupiterResponse:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return [{"id": "So11111111111111111111111111111111111111112"}]


def test_solana_rpc_retries_transient_ssl_failure(monkeypatch):
    monkeypatch.setenv("SOLANA_RPC_RETRIES", "2")
    monkeypatch.setattr("hello_agents.wallet.solana_fetcher.time.sleep", lambda _value: None)
    calls = 0

    def flaky_post(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("temporary SSL EOF")
        return _RpcResponse()

    monkeypatch.setattr("hello_agents.wallet.solana_fetcher.http_post", flaky_post)
    fetcher = SolanaBalanceFetcher("https://rpc.invalid/?api-key=private-value")
    assert fetcher._rpc("getBalance", ["wallet"]) == {"value": 123}
    assert calls == 2


def test_solana_rpc_error_does_not_expose_endpoint_secret(monkeypatch):
    monkeypatch.setenv("SOLANA_RPC_RETRIES", "1")
    monkeypatch.setattr("hello_agents.wallet.solana_fetcher.time.sleep", lambda _value: None)

    def failed_post(*_args, **_kwargs):
        raise httpx.ConnectError(
            "failure at https://rpc.invalid/?api-key=private-value"
        )

    monkeypatch.setattr("hello_agents.wallet.solana_fetcher.http_post", failed_post)
    fetcher = SolanaBalanceFetcher("https://rpc.invalid/?api-key=private-value")
    with pytest.raises(RuntimeError) as caught:
        fetcher._rpc("getBalance", ["wallet"])
    assert "连续 2 次请求失败" in str(caught.value)
    assert "private-value" not in str(caught.value)
    assert "rpc.invalid" not in str(caught.value)


def test_jupiter_read_retries_and_keeps_provider_identity(monkeypatch):
    clear_solana_asset_cache()
    monkeypatch.delenv("JUPITER_READ_429_RETRIES", raising=False)
    monkeypatch.setenv("JUPITER_READ_RETRIES", "2")
    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.time.sleep", lambda _value: None)
    calls = 0

    def flaky_get(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("temporary SSL failure")
        return _JupiterResponse()

    monkeypatch.setattr("hello_agents.trading.tools.solana_assets.http_get", flaky_get)
    rows = DiscoverSolanaAssetsTool()._get("toporganicscore/1h", {"limit": 2})
    assert rows[0]["id"].startswith("So111")
    assert calls == 2


def test_prompt_separates_rpc_and_jupiter_and_forbids_unverified_gas_number():
    assert "不要把 Jupiter API 故障说成 Solana RPC 故障" in TRADING_SYSTEM_PROMPT
    assert "不要凭经验随意要求用户保留 0.05～0.1 SOL" in TRADING_SYSTEM_PROMPT
    assert "不得回复「已记录」「已保存」「已记住」" in TRADING_SYSTEM_PROMPT
