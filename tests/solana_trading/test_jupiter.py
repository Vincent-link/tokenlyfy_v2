import asyncio
import base64
import json

import httpx
import pytest

from hello_agents.solana_trading.jupiter import JupiterClient, JupiterError


@pytest.mark.parametrize("height", [None, 444580742, 9007199254740993])
def test_execute_uses_swap_v2_string_block_height_contract(height):
    async def run():
        received = []

        async def handler(request):
            assert request.method == "POST"
            assert request.url.path == "/swap/v2/execute"
            body = json.loads(request.content)
            received.append(body)
            if "lastValidBlockHeight" in body and not isinstance(body["lastValidBlockHeight"], str):
                return httpx.Response(400, json={"error": "Expected string block height"})
            return httpx.Response(200, json={"status": "Success", "signature": "fixture-signature"})

        client = JupiterClient(swap_base_url="https://jupiter.test/swap/v2")
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            result = await client.execute(signed_transaction="signed-fixture", request_id="fixture-request",
                                          last_valid_block_height=height)
        finally:
            await client.aclose()
        assert result["status"] == "Success"
        expected = {"signedTransaction": "signed-fixture", "requestId": "fixture-request"}
        if height is not None:
            expected["lastValidBlockHeight"] = str(height)
        assert received == [expected]

    asyncio.run(run())


@pytest.mark.parametrize("failure", [400, 500, "timeout"])
def test_execute_does_not_resubmit_after_an_upstream_error(failure):
    async def run():
        calls = []

        async def handler(request):
            calls.append(request)
            if failure == "timeout":
                raise httpx.ReadTimeout("execution result unavailable", request=request)
            return httpx.Response(failure, json={"error": "execution result unavailable"})

        client = JupiterClient()
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(JupiterError) as error:
                await client.execute(signed_transaction="signed-fixture", request_id="fixture-request",
                                     last_valid_block_height=444580742)
            assert error.value.status_code == (504 if failure == "timeout" else failure)
            assert len(calls) == 1
        finally:
            await client.aclose()

    asyncio.run(run())


def _expiry_transaction():
    from solders.hash import Hash
    from solders.keypair import Keypair
    from solders.message import MessageV0
    from solders.transaction import VersionedTransaction

    payer = Keypair()
    message = MessageV0.try_compile(payer.pubkey(), [], [], Hash.default())
    return base64.b64encode(bytes(VersionedTransaction(message, [payer]))).decode()


@pytest.mark.parametrize("result", [None, {}, {"value": []}, {"context": {"slot": 100}, "value": [False]},
                                  {"context": {"slot": 100}, "value": [{}]},
                                  {"context": {"slot": 99}, "value": [None]}])
def test_absence_requires_complete_fresh_rpc_response(result):
    async def run():
        client = JupiterClient()
        async def rpc(method, params):
            assert params[1]["searchTransactionHistory"] is True
            return {"result": result}
        client._rpc = rpc
        try:
            with pytest.raises(JupiterError):
                await client.signature_status("signature", min_context_slot=100)
        finally:
            await client.aclose()
    asyncio.run(run())


@pytest.mark.parametrize("valid,height,expected", [(True, 500, None), (False, 123, None), (False, 124, 900)])
def test_expiry_requires_finalized_height_and_message_blockhash(valid, height, expected):
    async def run():
        client = JupiterClient()
        calls = []
        async def rpc(method, params):
            calls.append(method)
            assert params[-1]["commitment"] == "finalized"
            if method == "isBlockhashValid":
                assert params[0] == "11111111111111111111111111111111"
                return {"result": {"context": {"slot": 900}, "value": valid}}
            assert method == "getBlockHeight"
            assert params[0]["minContextSlot"] == 900
            return {"result": height}
        client._rpc = rpc
        try:
            assert await client.expired_blockhash_slot(_expiry_transaction(), 123) == expected
            if valid:
                assert calls == ["isBlockhashValid"]
        finally:
            await client.aclose()
    asyncio.run(run())


@pytest.mark.parametrize("payload", [{}, {"result": {"value": False}},
                                    {"result": {"context": {"slot": 100}, "value": "false"}}])
def test_malformed_blockhash_evidence_cannot_expire_a_trade(payload):
    async def run():
        client = JupiterClient()
        async def rpc(*_args):
            return payload
        client._rpc = rpc
        try:
            with pytest.raises(JupiterError):
                await client.expired_blockhash_slot(_expiry_transaction(), 123)
        finally:
            await client.aclose()
    asyncio.run(run())


def test_wallet_order_caps_priority_fees_and_disables_tips():
    async def run():
        orders = []

        async def handler(request):
            if request.url.path.endswith('/program-id-to-label'):
                return httpx.Response(200, json={"known": "Meteora DLMM", "other": "Unknown DEX"})
            orders.append(dict(request.url.params))
            return httpx.Response(200, json={"requestId": "fixture-request"})

        client = JupiterClient()
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            await client.order(input_mint="input", output_mint="output", amount="1", taker="wallet")
            await client.order(input_mint="input", output_mint="output", amount="1")
        finally:
            await client.aclose()
        # Full budget is 100,000: reserve 5,000 for the single signature and one
        # lamport for priority-price rounding. This is a cap, not a fixed fee.
        assert orders[0]["priorityFeeLamports"] == "94999"
        assert orders[0]["broadcastFeeType"] == "maxCap"
        # Omit tips: Jupiter rejects an explicit zero. Any unexpected tip in
        # the returned message is still rejected as an outer instruction.
        assert "jitoTipLamports" not in orders[0]
        assert orders[0]["excludeDexes"] == "Unknown DEX"
        assert "priorityFeeLamports" not in orders[1]

    asyncio.run(run())


def test_jupiter_timeout_has_stable_public_code():
    async def run() -> None:
        async def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("upstream stalled", request=request)

        client = JupiterClient(timeout_seconds=0.01)
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
        try:
            with pytest.raises(JupiterError) as error:
                await client.order(
                    input_mint="input",
                    output_mint="output",
                    amount="1",
                )
            assert error.value.code == "UPSTREAM_TIMEOUT"
            assert error.value.status_code == 504
            assert error.value.provider == "jupiter"
        finally:
            await client.aclose()

    asyncio.run(run())


def test_route_exclusions_narrow_policy_without_leaking_into_next_order():
    async def run():
        orders, lists = [], []

        async def handler(request):
            if request.url.path.endswith('/program-id-to-label'):
                lists.append(request)
                return httpx.Response(200, json={
                    "one": "Whirlpool", "two": "BisonFi", "three": "Unknown DEX",
                })
            orders.append(dict(request.url.params))
            return httpx.Response(200, json={"requestId": "fixture-request"})

        client = JupiterClient()
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            args = dict(input_mint="input", output_mint="output", amount="1000000", taker="wallet", slippage_bps=50)
            await client.order(**args, exclude_dexes=("BisonFi", "Unknown DEX"))
            await client.order(**args)
        finally:
            await client.aclose()
        assert orders[0]["excludeDexes"] == "BisonFi,Unknown DEX"
        assert orders[1]["excludeDexes"] == "Unknown DEX"
        assert len(lists) == 1
        assert all(order["excludeRouters"] == "jupiterz,dflow,okx" for order in orders)
        assert all(order["amount"] == "1000000" and order["slippageBps"] == "50" for order in orders)
        assert all("dexes" not in order for order in orders)  # /order ignores this parameter.

    asyncio.run(run())


def test_discovery_recovers_from_a_stalled_pooled_connection():
    async def run() -> None:
        async def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("pooled connection stalled", request=request)

        async def recovered_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[{"id": "mint", "symbol": "TOKEN"}])

        client = JupiterClient(timeout_seconds=0.01)
        await client._client.aclose()
        failed_client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
        recovered_client = httpx.AsyncClient(transport=httpx.MockTransport(recovered_handler))
        client._client = failed_client
        client._new_http_client = lambda: recovered_client  # type: ignore[method-assign]
        try:
            rows = await client.category("toporganicscore", "1h", 20)
            assert rows == [{"id": "mint", "symbol": "TOKEN"}]
            assert client._client is recovered_client
            assert failed_client in client._retired_clients
        finally:
            await client.aclose()

    asyncio.run(run())


def test_swap_order_does_not_retry_a_timeout():
    async def run() -> None:
        calls = 0

        async def timeout_handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout("order stalled", request=request)

        client = JupiterClient(timeout_seconds=0.01)
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
        try:
            with pytest.raises(JupiterError):
                await client.order(input_mint="input", output_mint="output", amount="1")
            assert calls == 1
        finally:
            await client.aclose()

    asyncio.run(run())


def test_solana_rpc_timeout_is_attributed_to_rpc():
    async def run() -> None:
        async def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("rpc stalled", request=request)

        client = JupiterClient(timeout_seconds=0.01)
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler))
        try:
            with pytest.raises(JupiterError) as error:
                await client.wallet_balance_atomic("wallet", "So11111111111111111111111111111111111111112")
            assert error.value.code == "UPSTREAM_TIMEOUT"
            assert error.value.status_code == 504
            assert error.value.provider == "solana_rpc"
        finally:
            await client.aclose()

    asyncio.run(run())


def test_documented_failed_to_get_quotes_response_has_stable_code():
    async def run() -> None:
        async def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, json={"error": "Failed to get quotes"})

        client = JupiterClient()
        await client._client.aclose()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            with pytest.raises(JupiterError) as error:
                await client.order(
                    input_mint="input",
                    output_mint="output",
                    amount="1",
                )
            assert error.value.code == "JUPITER_QUOTES_UNAVAILABLE"
            assert error.value.status_code == 400
            assert str(error.value) == "Failed to get quotes"
        finally:
            await client.aclose()

    asyncio.run(run())
