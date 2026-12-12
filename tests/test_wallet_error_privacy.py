from __future__ import annotations

import requests
import pytest

from hello_agents.trading.tools.chain_balance import ChainBalanceTool
from hello_agents.wallet.balance_types import (
    ChainBalance,
    ChainId,
    Connection,
    NativeBalance,
)
from hello_agents.wallet.evm_fetcher import EVMBalanceFetcher
from hello_agents.wallet.registry import ChainFetcherRegistry
from hello_agents.wallet.solana_fetcher import SolanaBalanceFetcher


PRIVATE_RPC_URL = "https://rpc.private.invalid/?api-key=PRIVATE_RPC_SENTINEL"
PRIVATE_ADDRESS = "PrivateWalletAddressSentinel111111111111111111111"


class _ExplodingFetcher:
    chain_id = ChainId.SOLANA

    def fetch(self, _address: str):
        raise RuntimeError(f"provider failed at {PRIVATE_RPC_URL} for {PRIVATE_ADDRESS}")


class _ExplodingRegistry:
    def fetch_all_chains(self, _connections):
        raise RuntimeError(f"provider failed at {PRIVATE_RPC_URL} for {PRIVATE_ADDRESS}")


class _RpcErrorResponse:
    status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {
                "message": f"provider failed at {PRIVATE_RPC_URL} for {PRIVATE_ADDRESS}"
            },
        }


def _assert_private_values_absent(value: str) -> None:
    assert PRIVATE_RPC_URL not in value
    assert "PRIVATE_RPC_SENTINEL" not in value
    assert PRIVATE_ADDRESS not in value


def test_registry_replaces_fetcher_exception_with_stable_public_error(caplog):
    registry = ChainFetcherRegistry()
    registry.register(_ExplodingFetcher())
    connection = Connection(chain_id=ChainId.SOLANA, address=PRIVATE_ADDRESS)

    result = registry.fetch_all_chains([connection])

    assert result.errors == [
        "[WALLET_BALANCE_FETCH_FAILED] Solana 链余额暂时无法获取，请稍后重试。"
    ]
    _assert_private_values_absent("\n".join(result.errors))
    _assert_private_values_absent(result.to_summary())
    _assert_private_values_absent(caplog.text)
    assert "Priv…1111" in result.to_summary()


def test_chain_balance_summary_never_contains_full_address():
    balance = ChainBalance(
        chain_id=ChainId.SOLANA,
        address=PRIVATE_ADDRESS,
        native=NativeBalance(
            symbol="SOL",
            amount_raw="1",
            amount_human="0.000000001",
            decimals=9,
        ),
    )

    summary = balance.to_summary()

    _assert_private_values_absent(summary)
    assert "Priv…1111" in summary


def test_chain_balance_tool_does_not_return_unhandled_exception_details():
    tool = ChainBalanceTool(_ExplodingRegistry())

    output = tool.run(
        {
            "connections": [
                {"chain_id": "solana", "address": PRIVATE_ADDRESS},
            ]
        }
    )

    assert output == (
        "[WALLET_BALANCE_QUERY_FAILED] 查询余额失败："
        "链上数据服务暂时不可用，请稍后重试。"
    )
    _assert_private_values_absent(output)


def test_evm_transport_error_does_not_expose_rpc_url_or_exception_body(monkeypatch):
    def failed_post(*_args, **_kwargs):
        raise requests.ConnectionError(
            f"provider failed at {PRIVATE_RPC_URL} for {PRIVATE_ADDRESS}"
        )

    monkeypatch.setattr("hello_agents.wallet.evm_fetcher.requests.post", failed_post)
    fetcher = EVMBalanceFetcher(ChainId.ETHEREUM, PRIVATE_RPC_URL)

    with pytest.raises(RuntimeError) as caught:
        fetcher._rpc("eth_getBalance", [PRIVATE_ADDRESS, "latest"])

    message = str(caught.value)
    assert message.startswith("[WALLET_RPC_UNAVAILABLE]")
    _assert_private_values_absent(message)


@pytest.mark.parametrize(
    "fetcher_factory,post_path",
    [
        (
            lambda: SolanaBalanceFetcher(PRIVATE_RPC_URL),
            "hello_agents.wallet.solana_fetcher.requests.post",
        ),
        (
            lambda: EVMBalanceFetcher(ChainId.ETHEREUM, PRIVATE_RPC_URL),
            "hello_agents.wallet.evm_fetcher.requests.post",
        ),
    ],
)
def test_rpc_error_payload_is_never_returned_verbatim(
    monkeypatch, fetcher_factory, post_path
):
    monkeypatch.setattr(post_path, lambda *_args, **_kwargs: _RpcErrorResponse())
    fetcher = fetcher_factory()

    with pytest.raises(RuntimeError) as caught:
        fetcher._rpc("getBalance", [PRIVATE_ADDRESS])

    message = str(caught.value)
    assert "WALLET_RPC_REJECTED" in message
    _assert_private_values_absent(message)
