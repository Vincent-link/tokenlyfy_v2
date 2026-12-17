import asyncio
import base64
from pathlib import Path
from types import SimpleNamespace

import base58
import pytest
from nacl.signing import SigningKey

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.api.worker import reconcile_pending_trades
from hello_agents.solana_trading.models import SolanaToken, SwapOrderRequest
from hello_agents.solana_trading.jupiter import JupiterError
from hello_agents.solana_trading.risk import assess_token_risk
from hello_agents.solana_trading.service import (
    SolanaTradingService,
    TradingPolicyError,
    _price_impact_percent,
)
from hello_agents.solana_trading.storage import TradeIntentStore
from hello_agents.solana_trading.transaction_validation import validate_signed_transaction

SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6H8AdbB2qfEJj4WG"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
TRADE_STAGE_FLAGS = (
    "SOLANA_TRADING_ENABLED",
    "SOLANA_TRADE_PIPELINE_V2",
    "SOLANA_PREPARE_ENABLED",
    "SOLANA_SUBMIT_ENABLED",
    "SOLANA_RECONCILE_ENABLED",
)


@pytest.fixture(autouse=True)
def _enable_trade_stages_for_unit_tests(monkeypatch):
    """Unit fixtures opt in explicitly; production code remains fail-closed."""

    for name in TRADE_STAGE_FLAGS:
        monkeypatch.setenv(name, "1")


def _token(mint: str, symbol: str, *, verified: bool = True, liquidity: float = 5_000_000):
    return {
        "id": mint,
        "symbol": symbol,
        "name": symbol,
        "decimals": 9 if symbol == "SOL" else 6,
        "isVerified": verified,
        "holderCount": 50_000,
        "organicScore": 90,
        "liquidity": liquidity,
        "firstPool": {"createdAt": "2022-01-01T00:00:00Z"},
        "audit": {
            "mintAuthorityDisabled": True,
            "freezeAuthorityDisabled": True,
            "topHoldersPercentage": 10,
        },
        "stats24h": {"buyVolume": 1_000_000, "sellVolume": 900_000},
    }


class FakeJupiter:
    signature = "sig123"
    async def expired_blockhash_slot(self, transaction, last_valid_block_height):
        return None

    async def search_tokens(self, query: str):
        rows = [
            _token(SOL, "SOL"),
            _token(USDC, "USDC"),
            _token(BONK, "BONK"),
            _token(CATE, "CATE")
            | {
                "tokenProgram": TOKEN_2022_PROGRAM,
                "firstPool": {"createdAt": "2099-01-01T00:00:00Z"},
            },
        ]
        wanted = set(query.split(","))
        return [row for row in rows if row["id"] in wanted or row["symbol"] in wanted]

    async def category(self, category: str, interval: str, limit: int):
        return [
            _token(SOL, "SOL"),
            _token("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "RISK", verified=False, liquidity=5_000),
        ]

    async def order(self, *, input_mint, output_mint, amount, taker=None, slippage_bps=None):
        result = {
            "requestId": "request-12345678",
            "inAmount": amount,
            "outAmount": "1000000",
            "otherAmountThreshold": "990000",
            "inUsdValue": "10",
            "priceImpactPct": "0.001",
            "feeBps": 2,
            "feeMint": USDC,
            "platformFee": {"amount": "200", "feeBps": 2, "feeMint": USDC},
            "router": "metis",
            "mode": "manual",
            "lastValidBlockHeight": 123,
        }
        result["transaction"] = "base64-transaction" if taker else None
        return result

    async def execute(self, *, signed_transaction, request_id, last_valid_block_height=None):
        return {"status": "Success", "signature": "sig123", "code": 0}


class HighImpactJupiter(FakeJupiter):
    async def order(self, **kwargs):
        result = await super().order(**kwargs)
        result["priceImpactPct"] = "25"
        return result


class BoundaryImpactJupiter(FakeJupiter):
    async def order(self, **kwargs):
        result = await super().order(**kwargs)
        result["priceImpactPct"] = "3"
        return result


class QuoteOverrideJupiter(FakeJupiter):
    def __init__(self, field: str, value):
        self.field = field
        self.value = value

    async def order(self, **kwargs):
        result = await super().order(**kwargs)
        if self.value is _MISSING:
            result.pop(self.field, None)
        else:
            result[self.field] = self.value
        return result


_MISSING = object()


class InterruptedExecuteJupiter(FakeJupiter):
    signature = "transaction-signature"
    async def execute(self, **_kwargs):
        raise RuntimeError(
            "connection reset after request write "
            "https://provider.invalid/private-key?token=must-not-persist"
        )

    async def signature_status(self, _signature: str):
        return None


class SubmittedJupiter(FakeJupiter):
    signature = "pending-signature"
    async def execute(self, **_kwargs):
        return {"status": "Pending", "signature": "pending-signature", "code": 0}

    async def signature_status(self, signature: str):
        assert signature == "pending-signature"
        return {"confirmationStatus": "finalized", "err": None}


class InsufficientGasJupiter(FakeJupiter):
    async def order(self, **kwargs):
        result = await super().order(**kwargs)
        return {
            **result,
            "transaction": "",
            "errorCode": 2,
            "errorMessage": "Insufficient funds for gas",
        }


class CountingJupiter(FakeJupiter):
    def __init__(self):
        self.order_calls = 0

    async def order(self, **kwargs):
        self.order_calls += 1
        return await super().order(**kwargs)


class BalanceAwareJupiter(FakeJupiter):
    def __init__(self, balances: dict[str, int]):
        self.balances = balances
        self.order_calls = 0

    async def wallet_balance_atomic(self, _wallet_address: str, mint: str):
        return self.balances.get(mint, 0)

    async def order(self, **kwargs):
        self.order_calls += 1
        return await super().order(**kwargs)


class WalletQuoteUnavailableJupiter(BalanceAwareJupiter):
    async def order(self, **kwargs):
        self.order_calls += 1
        if kwargs.get("taker"):
            raise JupiterError(
                "Failed to get quotes",
                status_code=400,
                code="JUPITER_QUOTES_UNAVAILABLE",
            )
        return await FakeJupiter.order(self, **kwargs)


class WalletInsufficientFundsJupiter(BalanceAwareJupiter):
    async def order(self, **kwargs):
        self.order_calls += 1
        result = await FakeJupiter.order(self, **kwargs)
        if kwargs.get("taker"):
            result.update({
                "transaction": "",
                "errorCode": 1,
                "errorMessage": "Insufficient funds",
            })
        return result


class RecoverableExecuteJupiter(FakeJupiter):
    signature = "recovered-signature"
    def __init__(self):
        self.execute_calls = 0

    async def execute(self, **_kwargs):
        self.execute_calls += 1
        if self.execute_calls == 1:
            raise RuntimeError("response lost")
        return {"status": "Pending", "signature": "recovered-signature", "code": 0}

    async def signature_status(self, signature: str):
        if self.execute_calls == 1:
            return None
        assert signature == "recovered-signature"
        return {"confirmationStatus": "finalized", "err": None}


class FixtureSemanticValidator:
    """Isolate state-machine tests from RPC; binary attacks have their own suite."""
    async def verify(self, **_kwargs):
        return {"fixture": True}

    @staticmethod
    def summary(_proof):
        return {"fixture": True}

    @staticmethod
    def check_record(intent, **_kwargs):
        assert intent.get("validation") == {"fixture": True}

    async def verify_confirmed(self, intent):
        self.check_record(intent)
        return True


def _service(tmp_path: Path, client=None) -> SolanaTradingService:
    storage = TradingStorage(db_path=str(tmp_path / "trades.db"), migrate_json=False)
    return SolanaTradingService(
        client or FakeJupiter(),
        TradeIntentStore(storage),
        semantic_validation_available=True,
        semantic_validator=FixtureSemanticValidator(),
        transaction_validator=lambda *_args: SimpleNamespace(
            prepared_message_hash="prepared-hash",
            signed_message_hash="signed-hash",
            wallet_signature="wallet-signature",
            transaction_signature=getattr(client, "signature", "sig123"),
        ),
    )


class RouteSequenceJupiter(FakeJupiter):
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = []

    async def order(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes[min(len(self.calls) - 1, len(self.outcomes) - 1)]
        if isinstance(outcome, Exception):
            raise outcome
        result = await super().order(**{key: value for key, value in kwargs.items() if key != "exclude_dexes"})
        return {**result, "requestId": f"route-request-{len(self.calls)}", "outcome": outcome}

    async def execute(self, **kwargs):
        raise AssertionError("fallback must never execute")


class RouteSequenceValidator(FixtureSemanticValidator):
    async def verify(self, *, order, **kwargs):
        outcome = order["outcome"]
        if outcome != "valid":
            code, reason, label = outcome
            raise TradingPolicyError("Rejected route", code=code,
                                     details={"route_reason": reason, "unsupported_dex": label})
        return {"fixture": True}


def _route_service(tmp_path, outcomes):
    client = RouteSequenceJupiter(outcomes)
    service = _service(tmp_path, client)
    service._semantic_validator = RouteSequenceValidator()
    return service, client, SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="1000000", slippage_bps=50)


def _unsupported(label):
    return ("TRANSACTION_ROUTE_UNSUPPORTED", "dex_variant", label)


@pytest.mark.parametrize("stage", ["preview", "prepare"])
def test_route_retry_is_bounded_and_exclusions_accumulate(tmp_path, stage):
    service, client, request = _route_service(tmp_path, [
        _unsupported("BisonFi"), _unsupported("Meteora DLMM"), _unsupported("Whirlpool"), "valid",
    ])
    if stage == "preview":
        result = asyncio.run(service.preview(request, wallet_address="wallet-1"))
        assert result["submission"]["code"] == "TRANSACTION_ROUTE_UNSUPPORTED"
        assert "unsupported_dex" not in result["submission"]["details"]
    else:
        with pytest.raises(TradingPolicyError, match="Rejected route"):
            asyncio.run(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
    assert len(client.calls) == 3
    assert client.calls[1]["exclude_dexes"] == ("BisonFi",)
    assert client.calls[2]["exclude_dexes"] == ("BisonFi", "Meteora DLMM")
    assert service.intents.get_owned("route-request-3", "user-1", "wallet-1") is None


@pytest.mark.parametrize("code,reason,label", [
    ("TRANSACTION_POLICY_REJECTED", "dex_variant", "BisonFi"),
    ("TRANSACTION_SIMULATION_FAILED", None, "BisonFi"),
    ("NETWORK_FEE_LIMIT_EXCEEDED", None, "BisonFi"),
    ("TRANSACTION_ROUTE_UNSUPPORTED", "extra_instruction", "BisonFi"),
    ("TRANSACTION_ROUTE_UNSUPPORTED", "dex_variant", "Untrusted label"),
])
def test_security_rejections_cannot_trigger_route_fallback(tmp_path, code, reason, label):
    service, client, request = _route_service(tmp_path, [(code, reason, label), "valid"])
    preview = asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert preview["submission"]["enabled"] is False
    assert preview["submission"]["code"] == code
    assert len(client.calls) == 1


def test_provider_ignoring_exclusions_does_not_loop(tmp_path):
    service, client, request = _route_service(tmp_path, [_unsupported("BisonFi")])
    preview = asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert preview["submission"]["enabled"] is False
    assert len(client.calls) == 2


def test_no_alternative_keeps_reference_quote_blocked(tmp_path):
    service, client, request = _route_service(tmp_path, [
        _unsupported("BisonFi"), JupiterError("no route", code="JUPITER_QUOTES_UNAVAILABLE"),
    ])
    preview = asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert preview["output"]["amount"] == "1"
    assert preview["submission"]["code"] == "TRANSACTION_ROUTE_UNSUPPORTED"
    assert len(client.calls) == 2


def test_route_retry_preserves_rate_limit_and_cancellation(tmp_path):
    async def run():
        service, client, request = _route_service(tmp_path, [
            _unsupported("BisonFi"), JupiterError("rate limit", code="UPSTREAM_RATE_LIMITED", status_code=429),
        ])
        with pytest.raises(JupiterError) as error:
            await service.preview(request, wallet_address="wallet-1")
        assert error.value.code == "UPSTREAM_RATE_LIMITED"
        assert len(client.calls) == 2

        cancelled = asyncio.Event()
        original = client.order

        async def hanging_order(**kwargs):
            if "exclude_dexes" not in kwargs:
                return await original(**kwargs)
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        client.calls.clear()
        client.order = hanging_order
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request), 0.02)
        assert cancelled.is_set()
        assert service.intents.get_owned("route-request-1", "user-1", "wallet-1") is None

    asyncio.run(run())


def test_alternative_quote_still_obeys_price_impact_limit(tmp_path):
    service, client, request = _route_service(tmp_path, [_unsupported("BisonFi"), "valid"])
    original = client.order

    async def expensive_alternative(**kwargs):
        order = await original(**kwargs)
        if "exclude_dexes" in kwargs:
            order["priceImpactPct"] = "25"
        return order

    client.order = expensive_alternative
    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
    assert error.value.code == "PRICE_IMPACT_TOO_HIGH"
    assert service.intents.get_owned("route-request-2", "user-1", "wallet-1") is None


@pytest.mark.parametrize("stage", ["preview", "prepare"])
def test_third_route_can_succeed_and_only_final_terms_are_returned(tmp_path, stage):
    service, client, request = _route_service(tmp_path, [
        _unsupported("BisonFi"), _unsupported("Whirlpool"), "valid",
    ])
    original = client.order

    async def changing_quote(**kwargs):
        order = await original(**kwargs)
        order["outAmount"] = str(1_000_000 * len(client.calls))
        order["otherAmountThreshold"] = str(995_000 * len(client.calls))
        order["transaction"] = f"synthetic-transaction-route-{len(client.calls)}"
        return order

    client.order = changing_quote
    if stage == "preview":
        result = asyncio.run(service.preview(request, wallet_address="wallet-1"))
        assert result["submission"]["enabled"] is True
        assert service.intents.get_owned("route-request-3", "user-1", "wallet-1") is None
    else:
        result = asyncio.run(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
        assert result["requestId"] == "route-request-3"
        stored = service.intents.get_owned("route-request-3", "user-1", "wallet-1")
        assert stored["order"]["transaction"] == result["transaction"] == "synthetic-transaction-route-3"
    assert result["output"]["amount"] == "3"
    assert result["minimumReceived"] == "2.985 USDC"
    assert service.intents.get_owned("route-request-1", "user-1", "wallet-1") is None
    assert service.intents.get_owned("route-request-2", "user-1", "wallet-1") is None
    assert len(client.calls) == 3


@pytest.mark.parametrize("field,value,expected", [
    ("transaction", None, "TRANSACTION_NOT_READY"),
    ("requestId", None, "TRANSACTION_NOT_READY"),
    ("inUsdValue", "NaN", "INVALID_QUOTE_USD_VALUE"),
    ("inUsdValue", "1000000000", "ORDER_VALUE_LIMIT_EXCEEDED"),
    ("priceImpactPct", "NaN", "INVALID_QUOTE_PRICE_IMPACT"),
])
def test_invalid_alternative_is_never_persisted(tmp_path, field, value, expected):
    service, client, request = _route_service(tmp_path, [_unsupported("BisonFi"), "valid"])
    original = client.order

    async def invalid_order(**kwargs):
        order = await original(**kwargs)
        if "exclude_dexes" in kwargs:
            order[field] = value
        return order

    client.order = invalid_order
    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
    assert error.value.code == expected
    assert len(client.calls) == 2
    assert service.intents.get_owned("route-request-2", "user-1", "wallet-1") is None


def test_no_route_in_a_successful_http_response_preserves_blocked_quote(tmp_path):
    service, client, request = _route_service(tmp_path, [_unsupported("BisonFi"), "valid"])
    original = client.order

    async def no_route(**kwargs):
        order = await original(**kwargs)
        if "exclude_dexes" in kwargs:
            return {"errorCode": "NO_ROUTES", "errorMessage": "Failed to get quotes"}
        return order

    client.order = no_route
    result = asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert result["submission"]["code"] == "TRANSACTION_ROUTE_UNSUPPORTED"
    assert result["output"]["amount"] == "1"
    assert len(client.calls) == 2


def test_wallet_halted_during_route_search_stops_before_next_order(tmp_path):
    service, client, request = _route_service(tmp_path, [_unsupported("BisonFi"), "valid"])
    service.intents.wallet_halted = lambda _wallet: len(client.calls) > 0
    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
    assert error.value.code == "WALLET_TRADING_HALTED"
    assert len(client.calls) == 1


def test_cancelling_alternative_validation_does_not_create_an_intent(tmp_path):
    async def run():
        service, client, request = _route_service(tmp_path, [_unsupported("BisonFi"), "valid"])
        entered, cancelled = asyncio.Event(), asyncio.Event()
        original = service._semantic_validator.verify

        async def verify(**kwargs):
            if kwargs["order"]["outcome"] != "valid":
                return await original(**kwargs)
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        service._semantic_validator.verify = verify
        task = asyncio.create_task(service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cancelled.is_set()
        assert len(client.calls) == 2
        assert service.intents.get_owned("route-request-2", "user-1", "wallet-1") is None

    asyncio.run(run())


def test_concurrent_wallet_requests_keep_pair_amount_slippage_and_exclusions_separate(tmp_path):
    async def run():
        both_started = asyncio.Event()
        calls = {"wallet-a": [], "wallet-b": []}
        labels = {"wallet-a": "BisonFi", "wallet-b": "Whirlpool"}

        class ConcurrentClient(FakeJupiter):
            async def order(self, **kwargs):
                wallet = kwargs["taker"]
                calls[wallet].append(kwargs)
                first = len(calls[wallet]) == 1
                if first:
                    if all(calls.values()):
                        both_started.set()
                    await both_started.wait()
                order = await super().order(**{key: value for key, value in kwargs.items() if key != "exclude_dexes"})
                return {**order, "outcome": _unsupported(labels[wallet]) if first else "valid"}

        service = _service(tmp_path, ConcurrentClient())
        service._semantic_validator = RouteSequenceValidator()
        requests = {
            "wallet-a": SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="1000000", slippage_bps=50),
            "wallet-b": SwapOrderRequest(input_mint=BONK, output_mint=SOL, amount="2500000", slippage_bps=150),
        }
        results = await asyncio.wait_for(asyncio.gather(*[
            service.preview(request, wallet_address=wallet) for wallet, request in requests.items()
        ]), 1)
        assert all(result["submission"]["enabled"] for result in results)
        for wallet, request in requests.items():
            assert len(calls[wallet]) == 2
            assert "exclude_dexes" not in calls[wallet][0]
            assert calls[wallet][1]["exclude_dexes"] == (labels[wallet],)
            for call in calls[wallet]:
                assert (call["input_mint"], call["output_mint"], call["amount"], call["slippage_bps"]) == (
                    request.input_mint, request.output_mint, request.amount, request.slippage_bps,
                )

    asyncio.run(run())


def _versioned_transaction_pair(signing_key: SigningKey, *, marker: int = 7):
    wallet_key = bytes(signing_key.verify_key)
    other_key = bytes([marker]) * 32
    message = (
        bytes([0x80, 1, 0, 1])
        + bytes([2])
        + wallet_key
        + other_key
        + bytes([marker + 1]) * 32
        + bytes([0])
        + bytes([0])
    )
    signature = signing_key.sign(message).signature
    prepared = bytes([1]) + bytes(64) + message
    signed = bytes([1]) + signature + message
    return (
        base64.b64encode(prepared).decode("ascii"),
        base64.b64encode(signed).decode("ascii"),
        base58.b58encode(wallet_key).decode("ascii"),
        signature,
    )


def test_risk_information_is_explainable_without_deciding_execution():
    safe = assess_token_risk(SolanaToken.from_jupiter(_token(SOL, "SOL")))
    risky = assess_token_risk(
        SolanaToken.from_jupiter(
            _token(
                "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                "RISK",
                verified=False,
                liquidity=1_000,
            )
            | {
                "holderCount": 50,
                "organicScore": 5,
                "audit": {
                    "mintAuthorityDisabled": False,
                    "freezeAuthorityDisabled": False,
                    "topHoldersPercentage": 75,
                },
            }
        )
    )
    assert safe.eligible_for_discovery is True
    assert safe.reasons
    assert risky.level == "critical"
    assert risky.eligible_for_swap is True
    assert len(risky.warnings) >= 4

    high = assess_token_risk(
        SolanaToken.from_jupiter(
            _token(
                "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                "HIGH",
                liquidity=300_000,
            )
            | {
                "holderCount": 2_000,
                "organicScore": 40,
                "audit": {
                    "mintAuthorityDisabled": False,
                    "freezeAuthorityDisabled": True,
                    "topHoldersPercentage": 30,
                },
            }
        )
    )
    assert high.level == "high"
    assert high.eligible_for_swap is True


def test_discovery_filters_out_unsafe_assets(tmp_path: Path):
    candidates = asyncio.run(_service(tmp_path).discover(limit=10))
    assert [candidate.token.symbol for candidate in candidates] == ["SOL"]


def test_preview_is_neutral_for_token_2022_and_non_sol_pairs(tmp_path: Path):
    service = _service(tmp_path)
    token_2022 = asyncio.run(
        service.preview(
            SwapOrderRequest(
                input_mint=SOL,
                output_mint=CATE,
                amount="10000000",
                slippage_bps=100,
            )
        )
    )
    assert token_2022["output"]["symbol"] == "CATE"
    assert token_2022["execution"]["outputMint"] == CATE

    non_sol_pair = asyncio.run(
        service.preview(
            SwapOrderRequest(
                input_mint=USDC,
                output_mint=BONK,
                amount="1000000",
                slippage_bps=100,
            )
        )
    )
    assert non_sol_pair["input"]["symbol"] == "USDC"
    assert non_sol_pair["output"]["symbol"] == "BONK"

    order = asyncio.run(
        service.create_order(
            user_id="neutral-user",
            wallet_address="neutral-wallet",
            request=SwapOrderRequest(
                input_mint=SOL,
                output_mint=CATE,
                amount="10000000",
                slippage_bps=100,
            ),
        )
    )
    assert order["requestId"] == "request-12345678"


def test_high_price_impact_is_blocked_with_stable_code(tmp_path: Path):
    service = _service(tmp_path, HighImpactJupiter())
    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(
            service.preview(
                SwapOrderRequest(
                    input_mint=SOL,
                    output_mint=CATE,
                    amount="10000000",
                    slippage_bps=100,
                )
            )
        )
    assert captured.value.code == "PRICE_IMPACT_TOO_HIGH"
    assert captured.value.retryable is True
    assert captured.value.details == {
        "price_impact_pct": "25",
        "max_price_impact_pct": "3",
    }


def test_price_impact_equal_to_limit_is_allowed(tmp_path: Path):
    preview = asyncio.run(
        _service(tmp_path, BoundaryImpactJupiter()).preview(
            SwapOrderRequest(
                input_mint=SOL,
                output_mint=CATE,
                amount="10000000",
                slippage_bps=100,
            )
        )
    )
    assert preview["priceImpactPct"] == "3"


@pytest.mark.parametrize("configured", ["NaN", "Infinity", "-Infinity", "0", "-1", "nope"])
def test_invalid_order_usd_limit_fails_service_startup(tmp_path: Path, monkeypatch, configured):
    monkeypatch.setenv("SOLANA_MAX_ORDER_USD", configured)

    with pytest.raises(ValueError, match="SOLANA_MAX_ORDER_USD"):
        _service(tmp_path)


@pytest.mark.parametrize("configured", ["NaN", "Infinity", "0", "-1", "nope"])
def test_invalid_price_impact_limit_fails_service_startup(
    tmp_path: Path, monkeypatch, configured
):
    monkeypatch.setenv("SOLANA_MAX_PRICE_IMPACT_PCT", configured)

    with pytest.raises(ValueError, match="SOLANA_MAX_PRICE_IMPACT_PCT"):
        _service(tmp_path)


@pytest.mark.parametrize("quoted", [_MISSING, "NaN", "Infinity", "-1", "0", "nope"])
def test_invalid_quote_usd_value_is_rejected(tmp_path: Path, quoted):
    service = _service(tmp_path, QuoteOverrideJupiter("inUsdValue", quoted))

    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(
            service.preview(
                SwapOrderRequest(
                    input_mint=SOL,
                    output_mint=USDC,
                    amount="10000000",
                )
            )
        )
    assert captured.value.code == "INVALID_QUOTE_USD_VALUE"


@pytest.mark.parametrize("quoted", [_MISSING, "NaN", "Infinity", "nope"])
def test_invalid_quote_price_impact_is_rejected(tmp_path: Path, quoted):
    service = _service(tmp_path, QuoteOverrideJupiter("priceImpactPct", quoted))

    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(
            service.preview(
                SwapOrderRequest(
                    input_mint=SOL,
                    output_mint=USDC,
                    amount="10000000",
                )
            )
        )
    assert captured.value.code == "INVALID_QUOTE_PRICE_IMPACT"


def test_order_usd_value_above_limit_is_rejected(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SOLANA_MAX_ORDER_USD", "9.99")
    service = _service(tmp_path)

    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(
            service.preview(
                SwapOrderRequest(
                    input_mint=SOL,
                    output_mint=USDC,
                    amount="10000000",
                )
            )
        )
    assert captured.value.code == "ORDER_VALUE_LIMIT_EXCEEDED"
    assert captured.value.details == {"order_usd": "10", "max_order_usd": "9.99"}


def test_global_trading_switch_blocks_preview_order_and_execute(tmp_path: Path, monkeypatch):
    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )

    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    with pytest.raises(TradingPolicyError, match="风控开关暂停"):
        asyncio.run(service.preview(request))
    with pytest.raises(TradingPolicyError, match="风控开关暂停"):
        asyncio.run(
            service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
        )

    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "1")
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    monkeypatch.setenv("SOLANA_TRADING_ENABLED", "0")
    with pytest.raises(TradingPolicyError, match="风控开关暂停"):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )


def test_missing_trade_flags_fail_closed(tmp_path: Path, monkeypatch):
    for name in TRADE_STAGE_FLAGS:
        monkeypatch.delenv(name, raising=False)

    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )

    assert service.trading_enabled is False
    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(service.preview(request))
    assert captured.value.code == "TRADING_DISABLED"


@pytest.mark.parametrize(
    ("submit_enabled", "semantic_available", "expected"),
    [
        (False, False, {"enabled": False, "code": "SUBMIT_DISABLED"}),
        (False, True, {"enabled": False, "code": "SUBMIT_DISABLED"}),
        (True, False, {"enabled": False, "code": "SEMANTIC_VALIDATION_UNAVAILABLE"}),
        (True, True, {"enabled": False, "code": "SUBMISSION_WALLET_REQUIRED"}),
    ],
)
def test_preview_reports_submission_availability_without_creating_an_intent(
    monkeypatch, submit_enabled, semantic_available, expected
):
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "1" if submit_enabled else "0")

    class NoIntentWrites:
        def __getattr__(self, name):
            raise AssertionError(f"read-only preview must not access intent store: {name}")

    service = SolanaTradingService(
        FakeJupiter(), NoIntentWrites(), semantic_validation_available=semantic_available
    )
    request = SwapOrderRequest(input_mint=BONK, output_mint=USDC, amount="10000000")
    preview = asyncio.run(service.preview(request))
    assert preview["input"]["amount"] == "10"
    assert preview["output"]["symbol"] == "USDC"
    assert preview["submission"] == expected
    if not submit_enabled or not semantic_available:
        with pytest.raises(TradingPolicyError) as error:
            asyncio.run(service.execute(
                user_id="test-user", wallet_address="test-wallet",
                request_id="never-created", signed_transaction="never-signed",
            ))
        assert error.value.code == expected["code"]


def test_stage_switches_allow_independent_rollback(tmp_path: Path, monkeypatch):
    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )

    monkeypatch.setenv("SOLANA_PREPARE_ENABLED", "0")
    with pytest.raises(TradingPolicyError) as prepare_error:
        asyncio.run(service.preview(request))
    assert prepare_error.value.code == "PREPARE_DISABLED"

    monkeypatch.setenv("SOLANA_PREPARE_ENABLED", "1")
    order = asyncio.run(
        service.prepare_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    monkeypatch.setenv("SOLANA_SUBMIT_ENABLED", "0")
    with pytest.raises(TradingPolicyError) as submit_error:
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    assert submit_error.value.code == "SUBMIT_DISABLED"


def test_wallet_balance_preflight_returns_recoverable_amount_without_quote(tmp_path: Path):
    client = BalanceAwareJupiter({USDC: 3_820_000})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=USDC,
        output_mint=SOL,
        amount="5000000",
        slippage_bps=100,
    )

    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert error.value.code == "INSUFFICIENT_INPUT_BALANCE"
    assert error.value.details == {
        "asset": "USDC",
        "requested": "5",
        "available": "3.82",
        "suggested_amount": "3.82",
        "can_adjust_amount": True,
    }
    assert client.order_calls == 0


def test_prepare_classifies_sol_trade_plus_fee_reserve_shortfall(tmp_path: Path):
    client = WalletInsufficientFundsJupiter({SOL: 12_961_986})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=CATE,
        amount="10000000",
        slippage_bps=100,
    )

    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(
            service.prepare_order(
                user_id="user-1",
                wallet_address="wallet-1",
                request=request,
            )
        )
    assert error.value.code == "INSUFFICIENT_SOL_RESERVE"
    assert error.value.retryable is False
    assert error.value.details == {
        "asset": "SOL",
        "requested": "0.01",
        "available": "0.012961986",
        "can_adjust_amount": True,
        "provider": "jupiter",
    }


@pytest.mark.parametrize('input_mint,output_mint', [(USDC, SOL), (SOL, CATE)])
def test_prepare_keeps_quote_unavailable_generic_without_sol_reserve_evidence(tmp_path: Path, input_mint, output_mint):
    client = WalletQuoteUnavailableJupiter({input_mint: 20_000_000})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=input_mint,
        output_mint=output_mint,
        amount="1000000",
        slippage_bps=100,
    )

    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(
            service.prepare_order(
                user_id="user-1",
                wallet_address="wallet-1",
                request=request,
            )
        )
    assert error.value.code == "QUOTE_UNAVAILABLE"
    assert error.value.retryable is True


def test_preview_reports_insufficient_native_fee_when_rpc_proves_zero_sol(tmp_path: Path):
    client = WalletQuoteUnavailableJupiter({USDC: 20_000_000, SOL: 0})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=USDC,
        output_mint=CATE,
        amount="1000000",
        slippage_bps=100,
    )

    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert error.value.code == "INSUFFICIENT_NATIVE_FEE"
    assert error.value.retryable is False
    assert error.value.details["asset"] == "SOL"
    assert error.value.details["available"] == "0"
    assert error.value.details["can_adjust_amount"] is False


def test_preview_reports_sol_reserve_when_sol_swap_leaves_below_base_fee(tmp_path: Path):
    client = WalletQuoteUnavailableJupiter({SOL: 10_000_000})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=CATE,
        amount="10000000",
        slippage_bps=100,
    )

    with pytest.raises(TradingPolicyError) as error:
        asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert error.value.code == "INSUFFICIENT_SOL_RESERVE"
    assert error.value.retryable is False
    assert error.value.details["can_adjust_amount"] is True


def test_preview_keeps_quote_unavailable_when_wallet_has_sol_for_base_fee(tmp_path: Path):
    client = WalletQuoteUnavailableJupiter({USDC: 20_000_000, SOL: 5_000_000})
    service = _service(tmp_path, client)
    request = SwapOrderRequest(
        input_mint=USDC,
        output_mint=CATE,
        amount="1000000",
        slippage_bps=100,
    )

    with pytest.raises(JupiterError) as error:
        asyncio.run(service.preview(request, wallet_address="wallet-1"))
    assert error.value.code == "JUPITER_QUOTES_UNAVAILABLE"


def test_order_is_bound_to_authenticated_wallet_and_single_use(tmp_path: Path):
    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    assert order["requestId"] == "request-12345678"

    with pytest.raises(TradingPolicyError, match="不存在"):
        asyncio.run(
            service.execute(
                user_id="user-2",
                wallet_address="wallet-2",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )

    result = asyncio.run(
        service.execute(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id=order["requestId"],
            signed_transaction="signed-transaction-value-that-is-long-enough",
        )
    )
    assert result["status"] == "Success"
    # Provider success only means accepted/submitted; RPC confirmation is canonical.
    assert service.intent_status(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"]
    )["state"] == "submitted"
    with pytest.raises(TradingPolicyError, match="状态不可执行"):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )


def test_transport_error_is_unknown_instead_of_false_failure(tmp_path: Path, caplog):
    service = _service(tmp_path, InterruptedExecuteJupiter())
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    with pytest.raises(RuntimeError, match="connection reset"):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    status = service.intent_status(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"]
    )
    assert status["state"] == "unknown"
    assert status["errorCode"] == "execute_transport_error"
    assert status["error"] == "交易提交状态暂时无法确认，请稍后核对"
    assert "private-key" not in status["error"]
    assert "must-not-persist" not in status["error"]
    assert "solana_submission_unconfirmed request_id=request-12345678 operation=execute" in caplog.text
    assert "exception_type=RuntimeError" in caplog.text
    assert "private-key" not in caplog.text
    assert "must-not-persist" not in caplog.text


@pytest.mark.parametrize("upstream_status", [400, 401, 429, 500, 504])
def test_submit_failure_logs_provider_status_without_private_payload(tmp_path: Path, caplog, upstream_status):
    class RejectedExecuteJupiter(FakeJupiter):
        async def execute(self, **_kwargs):
            raise JupiterError("PRIVATE-SUBMISSION-ERROR https://provider.test/?api-key=private",
                               status_code=upstream_status, code="UPSTREAM_ERROR",
                               payload={"signedTransaction": "PRIVATE-SUBMISSION-PAYLOAD"})

    service = _service(tmp_path, RejectedExecuteJupiter())
    order = asyncio.run(service.create_order(
        user_id="user-1", wallet_address="wallet-1",
        request=SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="100000000", slippage_bps=100),
    ))
    with pytest.raises(JupiterError):
        asyncio.run(service.execute(user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"],
                                    signed_transaction="signed-transaction-value-that-is-long-enough"))
    status = service.intent_status(user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"])
    assert status["state"] == "unknown"
    assert f"provider=jupiter code=UPSTREAM_ERROR upstream_status={upstream_status}" in caplog.text
    assert "duration_ms=" in caplog.text
    assert "PRIVATE-SUBMISSION" not in caplog.text
    assert "api-key" not in caplog.text
    assert "signed-transaction" not in caplog.text


def test_submit_and_retry_fail_closed_without_semantic_validation(tmp_path: Path):
    storage = TradingStorage(db_path=str(tmp_path / "semantic-gate.db"), migrate_json=False)
    intents = TradeIntentStore(storage)
    client = RecoverableExecuteJupiter()
    validator = lambda *_args: SimpleNamespace(
        prepared_message_hash="prepared-hash",
        signed_message_hash="signed-hash",
        wallet_signature="wallet-signature",
        transaction_signature=getattr(client, "signature", "sig123"),
    )
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )

    blocked = SolanaTradingService(
        client,
        intents,
        transaction_validator=validator,
        semantic_validation_available=False,
        semantic_validator=FixtureSemanticValidator(),
    )
    order = asyncio.run(
        blocked.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    with pytest.raises(TradingPolicyError) as submit_error:
        asyncio.run(
            blocked.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    assert submit_error.value.code == "SEMANTIC_VALIDATION_UNAVAILABLE"
    assert client.execute_calls == 0

    enabled_for_fixture = SolanaTradingService(
        client,
        intents,
        transaction_validator=validator,
        semantic_validation_available=True,
        semantic_validator=FixtureSemanticValidator(),
    )
    with pytest.raises(RuntimeError, match="response lost"):
        asyncio.run(
            enabled_for_fixture.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    assert client.execute_calls == 1

    with pytest.raises(TradingPolicyError) as retry_error:
        asyncio.run(
            blocked.recover_submission(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
            )
        )
    assert retry_error.value.code == "SEMANTIC_VALIDATION_UNAVAILABLE"
    assert client.execute_calls == 1


def test_retry_exhaustion_keeps_original_signature_for_late_confirmation(tmp_path: Path):
    service = _service(tmp_path, InterruptedExecuteJupiter())
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    with pytest.raises(RuntimeError):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    with service.intents._storage._connect() as conn:
        conn.execute(
            "UPDATE solana_trade_intents SET attempt_count = 3 WHERE request_id = ?",
            (order["requestId"],),
        )
        conn.commit()

    recovered = asyncio.run(
        service.recover_submission(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id=order["requestId"],
        )
    )

    assert recovered["state"] == "unknown"
    assert recovered["errorCode"] == "execute_transport_error"
    persisted = service.intents.get_owned(order["requestId"], "user-1", "wallet-1")
    assert persisted is not None
    assert persisted["signed_transaction"] is None
    assert persisted["wallet_signature"] is None
    assert recovered["signature"] == "transaction-signature"

    async def late_confirmation(_signature):
        assert _signature == "transaction-signature"
        return {"confirmationStatus": "finalized", "err": None}

    service.client.signature_status = late_confirmation
    confirmed = asyncio.run(service.reconcile_intent(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"],
    ))
    assert confirmed["state"] == "confirmed"


def test_submitted_signature_can_be_reconciled_to_confirmed(tmp_path: Path):
    service = _service(tmp_path, SubmittedJupiter())
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    result = asyncio.run(
        service.execute(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id=order["requestId"],
            signed_transaction="signed-transaction-value-that-is-long-enough",
        )
    )
    assert result["status"] == "Pending"
    before = service.intent_status(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"]
    )
    assert before["state"] == "submitted"
    after = asyncio.run(
        service.reconcile_intent(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id=order["requestId"],
        )
    )
    assert after["state"] == "confirmed"
    assert after["signature"] == "pending-signature"


@pytest.mark.parametrize("expiry,late_status,expected", [
    (None, None, "unknown"),
    (900, None, "expired"),
    (900, {"confirmationStatus": "finalized", "err": None}, "confirmed"),
    (900, {"confirmationStatus": "processed", "err": None}, "submitted"),
    (900, {"confirmationStatus": "finalized", "err": {"InstructionError": [0, "Custom"]}}, "failed"),
])
def test_reconciliation_resolves_expiry_and_late_landing_without_replay(tmp_path, expiry, late_status, expected):
    class ExpiryClient(FakeJupiter):
        checks = 0
        async def signature_status(self, signature, *, min_context_slot=0):
            self.checks += 1
            if self.checks == 1:
                assert min_context_slot == 0
                return None
            assert min_context_slot == 900
            return late_status
        async def expired_blockhash_slot(self, transaction, last_valid_block_height):
            assert last_valid_block_height == 123
            return expiry
        async def execute(self, **_kwargs):
            pytest.fail("reconciliation must never broadcast")

    client = ExpiryClient()
    service = _service(tmp_path, client)
    order = asyncio.run(service.create_order(user_id="user-1", wallet_address="wallet-1",
        request=SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="100000000", slippage_bps=100)))
    request_id = order["requestId"]
    service.intents.mark_submitting(request_id, "user-1", "wallet-1",
        signed_transaction="signed-replay-material", wallet_signature="wallet-signature", signature_hint="pending-signature")
    service.intents.mark_unknown(request_id, "user-1", "wallet-1")
    params = dict(request_id=request_id, user_id="user-1", wallet_address="wallet-1")
    result = asyncio.run(service.reconcile_intent(**params))
    assert result["state"] == expected
    persisted = service.intents.get_owned(request_id, "user-1", "wallet-1")
    if expected == "expired":
        assert result["errorCode"] == "transaction_expired"
        assert "未完成" in result["error"]
        assert persisted["signed_transaction"] is None
        assert persisted["wallet_signature"] is None
        assert service.intents.list_reconcilable() == []
        assert asyncio.run(service.recover_submission(**params))["state"] == "expired"
        assert client.checks == 2
    elif expected == "confirmed":
        assert not service.intents.mark_expired_unlanded(**params, signature="pending-signature")
        assert service.intent_status(**params)["state"] == "confirmed"


def test_expiry_rpc_outage_keeps_original_pending_trade_locked(tmp_path):
    class Unavailable(InterruptedExecuteJupiter):
        async def expired_blockhash_slot(self, *_args):
            raise JupiterError("RPC unavailable")
    service = _service(tmp_path, Unavailable())
    order = asyncio.run(service.create_order(user_id="user-1", wallet_address="wallet-1",
        request=SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="100000000")))
    params = dict(request_id=order["requestId"], user_id="user-1", wallet_address="wallet-1")
    service.intents.mark_submitting(**params, signed_transaction="retain", signature_hint="pending-signature")
    service.intents.mark_unknown(**params)
    with pytest.raises(JupiterError):
        asyncio.run(service.reconcile_intent(**params))
    assert service.intent_status(**params)["state"] == "unknown"
    assert service.intents.get_owned(order["requestId"], "user-1", "wallet-1")["signed_transaction"] == "retain"


def test_background_reconciler_resolves_signed_intents_without_resubmitting(tmp_path: Path):
    service = _service(tmp_path, SubmittedJupiter())
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    asyncio.run(
        service.execute(
            user_id="user-1",
            wallet_address="wallet-1",
            request_id=order["requestId"],
            signed_transaction="signed-transaction-value-that-is-long-enough",
        )
    )

    pending = service.intents.list_reconcilable()
    assert [row["request_id"] for row in pending] == [order["requestId"]]
    assert asyncio.run(reconcile_pending_trades(service)) == 1
    assert service.intent_status(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"]
    )["state"] == "confirmed"
    assert service.intents.list_reconcilable() == []


def test_duplicate_provider_request_id_does_not_overwrite_existing_intent(tmp_path: Path):
    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    asyncio.run(service.create_order(user_id="user-1", wallet_address="wallet-1", request=request))
    with pytest.raises(ValueError, match="拒绝覆盖"):
        asyncio.run(service.create_order(user_id="user-2", wallet_address="wallet-2", request=request))


def test_preview_exposes_jupiter_fee_transparently(tmp_path: Path):
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
        slippage_bps=100,
    )
    preview = asyncio.run(_service(tmp_path).preview(request))
    assert preview["feeBps"] == 2
    assert preview["feePercent"] == pytest.approx(0.02)
    assert preview["platformFeeBps"] == 2
    assert preview["feeMint"] == USDC
    assert preview["tokenlyfyFeeApplied"] is False


def test_jupiter_price_impact_is_already_in_percentage_units():
    assert _price_impact_percent("0.5") == pytest.approx(0.5)
    assert _price_impact_percent("-3.2") == pytest.approx(3.2)


def test_jupiter_balance_errors_have_stable_machine_code(tmp_path: Path):
    service = _service(tmp_path, InsufficientGasJupiter())
    request = SwapOrderRequest(
        input_mint=USDC,
        output_mint=SOL,
        amount="1000000",
    )
    with pytest.raises(TradingPolicyError) as captured:
        asyncio.run(
            service.create_order(
                user_id="user-1",
                wallet_address="wallet-1",
                request=request,
            )
        )
    assert captured.value.code == "INSUFFICIENT_NATIVE_FEE"
    assert captured.value.details["asset"] == "SOL"


def test_trade_intent_transition_is_compare_and_swap(tmp_path: Path):
    service = _service(tmp_path)
    request = SwapOrderRequest(
        input_mint=SOL,
        output_mint=USDC,
        amount="100000000",
    )
    order = asyncio.run(
        service.create_order(user_id="user-1", wallet_address="wallet-1", request=request)
    )
    assert service.intents.mark_submitting(
        order["requestId"],
        "user-1",
        "wallet-1",
        signed_transaction="signed-value",
        prepared_message_hash="prepared-hash",
        signed_message_hash="signed-hash",
        wallet_signature="wallet-signature",
    ) is True
    assert service.intents.mark_submitting(
        order["requestId"], "user-1", "wallet-1", signed_transaction="different"
    ) is False
    stored = service.intents.get_owned(order["requestId"], "user-1", "wallet-1")
    assert stored is not None
    assert stored["state"] == "submitting"
    assert stored["signed_transaction"] == "signed-value"
    assert stored["prepared_message_hash"] == "prepared-hash"


def test_prepare_review_and_transaction_come_from_one_jupiter_order(tmp_path: Path):
    client = CountingJupiter()
    service = _service(tmp_path, client)
    prepared = asyncio.run(
        service.prepare_order(
            user_id="user-1",
            wallet_address="wallet-1",
            request=SwapOrderRequest(
                input_mint=SOL,
                output_mint=USDC,
                amount="100000000",
                slippage_bps=100,
            ),
        )
    )
    assert client.order_calls == 1
    assert prepared["requestId"] == "request-12345678"
    assert prepared["transaction"] == "base64-transaction"
    assert prepared["input"]["amount"] == "0.1"
    assert prepared["output"]["amount"] == "1"
    assert prepared["readiness"]["transactionReady"] is True


def test_signed_transaction_is_bound_to_prepared_message_and_wallet_signature():
    signing_key = SigningKey.generate()
    prepared, signed, wallet_address, signature = _versioned_transaction_pair(signing_key)
    validated = validate_signed_transaction(prepared, signed, wallet_address)
    assert validated.prepared_message_hash == validated.signed_message_hash
    assert validated.wallet_signature == base58.b58encode(signature).decode("ascii")
    assert validated.transaction_signature == validated.wallet_signature

    _, different_signed, _, _ = _versioned_transaction_pair(signing_key, marker=8)
    with pytest.raises(TradingPolicyError) as mismatch:
        validate_signed_transaction(prepared, different_signed, wallet_address)
    assert mismatch.value.code == "TRANSACTION_MESSAGE_MISMATCH"

    other_wallet = base58.b58encode(bytes(SigningKey.generate().verify_key)).decode("ascii")
    with pytest.raises(TradingPolicyError) as wrong_wallet:
        validate_signed_transaction(prepared, signed, other_wallet)
    assert wrong_wallet.value.code == "WALLET_NOT_REQUIRED_SIGNER"


def test_worker_recovers_exact_persisted_submission_after_lost_response(tmp_path: Path):
    client = RecoverableExecuteJupiter()
    service = _service(tmp_path, client)
    order = asyncio.run(
        service.create_order(
            user_id="user-1",
            wallet_address="wallet-1",
            request=SwapOrderRequest(input_mint=SOL, output_mint=USDC, amount="100000000"),
        )
    )
    with pytest.raises(RuntimeError, match="response lost"):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )
    assert asyncio.run(reconcile_pending_trades(service)) == 1
    status = service.intent_status(
        user_id="user-1", wallet_address="wallet-1", request_id=order["requestId"]
    )
    assert client.execute_calls == 2
    assert status["state"] == "confirmed"
    assert status["signature"] == "recovered-signature"


def test_discovery_cache_coalescing_and_stale_fallback(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SOLANA_DISCOVERY_CACHE_TTL_SECONDS", "60")
    monkeypatch.setenv("SOLANA_DISCOVERY_STALE_TTL_SECONDS", "600")
    monkeypatch.setenv("SOLANA_SEARCH_CACHE_TTL_SECONDS", "30")

    class CountingDiscoveryJupiter(FakeJupiter):
        def __init__(self) -> None:
            self.category_calls = 0
            self.search_calls = 0
            self.fail_category = False

        async def category(self, category: str, interval: str, limit: int):
            self.category_calls += 1
            if self.fail_category:
                raise JupiterError("rate limited", status_code=429, code="UPSTREAM_RATE_LIMITED")
            return await super().category(category, interval, limit)

        async def search_tokens(self, query: str):
            self.search_calls += 1
            return await super().search_tokens(query)

    client = CountingDiscoveryJupiter()
    service = _service(tmp_path, client)

    first = asyncio.run(service.discover_with_meta(category="toporganicscore", interval="1h", limit=10))
    second = asyncio.run(service.discover_with_meta(category="toporganicscore", interval="1h", limit=10))
    assert client.category_calls == 1
    assert first["cached"] is False
    assert first["stale"] is False
    assert second["cached"] is True
    assert second["stale"] is False
    assert len(second["candidates"]) == 1

    # Simulate fresh cache expiration followed by an upstream 429 failure -> serves stale snapshot.
    service.discovery_cache_ttl_seconds = 0.0
    client.fail_category = True
    stale = asyncio.run(service.discover_with_meta(category="toporganicscore", interval="1h", limit=10))
    assert stale["stale"] is True
    assert stale["cached"] is True
    assert [item.token.symbol for item in stale["candidates"]] == ["SOL"]

    # Search caching within TTL avoids duplicate upstream calls for identical query.
    first_search = asyncio.run(service.search("BONK", limit=10))
    second_search = asyncio.run(service.search("bonk", limit=10))
    assert client.search_calls == 1
    assert [row["symbol"] for row in first_search] == ["BONK"]
    assert [row["symbol"] for row in second_search] == ["BONK"]


def test_search_singleflight_deepcopy_shield_and_discovery_cache_helpers(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SOLANA_DISCOVERY_CACHE_TTL_SECONDS", "60")
    monkeypatch.setenv("SOLANA_SEARCH_CACHE_TTL_SECONDS", "30")

    SOL_MINT_LOWER = "so11111111111111111111111111111111111111112"
    JUP_MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"

    class GatedJupiter(FakeJupiter):
        def __init__(self) -> None:
            self.search_calls = 0
            self.queries_seen: list[str] = []
            self.search_started = asyncio.Event()
            self.release_search = asyncio.Event()
            self.discovery_started = asyncio.Event()
            self.release_discovery = asyncio.Event()
            self.gate_next_search = False
            self.gate_next_discovery = False

        async def search_tokens(self, query: str):
            self.search_calls += 1
            self.queries_seen.append(query)
            if self.gate_next_search:
                self.search_started.set()
                await self.release_search.wait()
            upper = query.upper()
            if upper == "SOL":
                return [_token(SOL, "SOL"), _token(USDC, "USDC")]
            if upper == "JUP":
                return [_token(JUP_MINT, "JUP")]
            return [_token(query if len(query) >= 32 else BONK, "TOK")]

        async def category(self, category: str, interval: str, limit: int):
            if self.gate_next_discovery:
                self.discovery_started.set()
                await self.release_discovery.wait()
            return await super().category(category, interval, limit)

    async def run() -> None:
        client = GatedJupiter()
        service = _service(tmp_path, client)

        # 1. Concurrent searches coalesce across case & limit, and cache subsequently.
        client.gate_next_search = True
        t1 = asyncio.create_task(service.search("SOL", limit=1))
        await client.search_started.wait()
        t2 = asyncio.create_task(service.search("sol", limit=2))
        client.release_search.set()
        first, second = await asyncio.gather(t1, t2)
        assert client.search_calls == 1
        assert len(first) == 1
        assert len(second) == 2

        cached = await service.search("SOL", limit=2)
        assert client.search_calls == 1
        assert len(cached) == 2

        # 2. Mutating returned rows/nested risk does not poison the cache.
        first[0]["symbol"] = "TAMPERED"
        first[0]["risk"]["reasons"].append("TAMPERED_REASON")
        after_mutation = await service.search("SOL", limit=2)
        assert after_mutation[0]["symbol"] == "SOL"
        assert "TAMPERED_REASON" not in after_mutation[0]["risk"]["reasons"]

        # 3. Cancelling one waiter does not cancel the shielded singleflight upstream task.
        client.search_started.clear()
        client.release_search.clear()
        waiter_to_cancel = asyncio.create_task(service.search("JUP", limit=1))
        await client.search_started.wait()
        surviving_waiter = asyncio.create_task(service.search("jup", limit=1))
        await asyncio.sleep(0)
        waiter_to_cancel.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter_to_cancel
        client.release_search.set()
        survived = await surviving_waiter
        assert client.search_calls == 2
        assert [row["symbol"] for row in survived] == ["JUP"]

        # 4. Base58 mint keys preserve case (case-only variants stay distinct).
        client.gate_next_search = False
        await service.search(SOL, limit=5)
        await service.search(SOL_MINT_LOWER, limit=5)
        assert client.search_calls == 4
        assert client.queries_seen[-2:] == [SOL, SOL_MINT_LOWER]

        # 5. Discovery cache peek and in-flight helpers track state accurately.
        assert service.get_cached_discovery(category="toporganicscore", interval="1h", limit=10) is None
        assert service.has_inflight_discovery(category="toporganicscore", interval="1h", limit=10) is False

        client.gate_next_discovery = True
        disc_task = asyncio.create_task(
            service.discover_with_meta(category="toporganicscore", interval="1h", limit=10)
        )
        await client.discovery_started.wait()
        assert service.has_inflight_discovery(category="toporganicscore", interval="1h", limit=10) is True
        client.release_discovery.set()
        await disc_task

        assert service.has_inflight_discovery(category="toporganicscore", interval="1h", limit=10) is False
        warm = service.get_cached_discovery(category="toporganicscore", interval="1h", limit=10)
        assert warm is not None and warm["cached"] is True and warm["stale"] is False
        service.discovery_cache_ttl_seconds = 0.0
        assert service.get_cached_discovery(category="toporganicscore", interval="1h", limit=10) is None

    asyncio.run(run())


def test_referral_injection_is_disabled_and_execution_guard_wires_main_flow(
    tmp_path: Path, monkeypatch
):
    from hello_agents.api import app as app_module
    from hello_agents.api import configuration as cfg
    from hello_agents.coingecko.models import (
        CoinGeckoPoolSnapshot,
        CoinGeckoTokenSecurity,
        CoinGeckoTokenSnapshot,
        OhlcvCandle,
    )
    from hello_agents.solana_trading.jupiter import JupiterClient
    from hello_agents.trading import runtime as trading_runtime

    monkeypatch.setenv("TOKENLYFY_REFERRAL_ACCOUNT", "SomeReferralPubkey1111111111111111111111")
    monkeypatch.setenv("TOKENLYFY_REFERRAL_FEE_BPS", "100")
    jup = JupiterClient()
    assert jup.referral_enabled is False
    asyncio.run(jup.aclose())

    monkeypatch.delenv("EXECUTION_AUDIT_ENABLED", raising=False)
    policy_off, _ = trading_runtime.get_intent_tool_policy(trading_runtime.INTENT_RISK)
    assert "audit_solana_execution_quality" not in policy_off

    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    policy_on, _ = trading_runtime.get_intent_tool_policy(trading_runtime.INTENT_RISK)
    assert "audit_solana_execution_quality" in policy_on

    monkeypatch.setenv("USER_PROFILE_DB_PATH", str(tmp_path / "app-cg.db"))
    monkeypatch.setenv("USER_PROFILE_SKIP_JSON_MIGRATE", "1")
    monkeypatch.setenv("PRICE_ALERT_MONITOR_ENABLED", "0")
    monkeypatch.setattr(cfg, "_probe_llm_api_key", lambda: None)
    monkeypatch.delenv("EXECUTION_AUDIT_ENABLED", raising=False)
    app_disabled = app_module.create_app()
    assert app_disabled.state.services.coingecko_client is None
    assert app_disabled.state.services.solana_trading.coingecko_client is None

    monkeypatch.setenv("EXECUTION_AUDIT_ENABLED", "1")
    app_enabled = app_module.create_app()
    assert app_enabled.state.services.coingecko_client is not None
    assert (
        app_enabled.state.services.solana_trading.coingecko_client
        is app_enabled.state.services.coingecko_client
    )

    class _BlockedCoinGecko:
        source_mode = "live_geckoterminal"

        async def fetch_solana_market_bundle(self, mint: str):
            return (
                CoinGeckoTokenSnapshot(mint=mint, symbol="BONK", name="Bonk", decimals=5, price_usd=0.00001),
                [CoinGeckoPoolSnapshot(address="pool1", name="Thin", reserve_usd=500.0)],
                CoinGeckoTokenSecurity(holder_count=20, top_10_holders_pct=92.0, mint_authority_active=True),
                [OhlcvCandle(timestamp=1, open=1.0, high=2.0, low=0.5, close=0.8, volume=10.0)],
            )

        async def fetch_token(self, mint: str):
            return CoinGeckoTokenSnapshot(mint=mint, symbol="SOL", name="Solana", decimals=9, price_usd=150.0)

    class _FailingCoinGecko:
        async def fetch_solana_market_bundle(self, _mint: str):
            raise RuntimeError("coingecko down")

        async def fetch_token(self, _mint: str):
            raise RuntimeError("coingecko down")

    storage = TradingStorage(db_path=str(tmp_path / "cg-guard.db"), migrate_json=False)
    req = SwapOrderRequest(input_mint=SOL, output_mint=BONK, amount="1000000000", slippage_bps=50)
    blocked_service = SolanaTradingService(
        FakeJupiter(),
        TradeIntentStore(storage),
        semantic_validation_available=True,
        semantic_validator=FixtureSemanticValidator(),
        coingecko_client=_BlockedCoinGecko(),
    )
    with pytest.raises(TradingPolicyError) as exc_info:
        asyncio.run(
            blocked_service.prepare_order(
                user_id="user-1",
                wallet_address="11111111111111111111111111111111",
                request=req,
            )
        )
    assert exc_info.value.code == "EXECUTION_RISK_BLOCKED"

    # Fail open by default on CoinGecko outage so transient telemetry failure does not brick swaps.
    monkeypatch.delenv("EXECUTION_AUDIT_FAIL_CLOSED", raising=False)
    fail_open_service = SolanaTradingService(
        FakeJupiter(),
        TradeIntentStore(storage),
        semantic_validation_available=True,
        semantic_validator=FixtureSemanticValidator(),
        coingecko_client=_FailingCoinGecko(),
    )
    prepared = asyncio.run(
        fail_open_service.prepare_order(
            user_id="user-1",
            wallet_address="11111111111111111111111111111111",
            request=req,
        )
    )
    assert prepared["requestId"] == "request-12345678"
