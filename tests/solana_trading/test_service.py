import asyncio
from pathlib import Path

import pytest

from hello_agents.api.trading_storage import TradingStorage
from hello_agents.solana_trading.models import SolanaToken, SwapOrderRequest
from hello_agents.solana_trading.risk import assess_token_risk
from hello_agents.solana_trading.service import (
    SolanaTradingService,
    TradingPolicyError,
    _price_impact_percent,
)
from hello_agents.solana_trading.storage import TradeIntentStore

SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BONK = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6H8AdbB2qfEJj4WG"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"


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


def _service(tmp_path: Path, client=None) -> SolanaTradingService:
    storage = TradingStorage(db_path=str(tmp_path / "trades.db"), migrate_json=False)
    return SolanaTradingService(client or FakeJupiter(), TradeIntentStore(storage))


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


def test_high_price_impact_is_reported_but_not_blocked(tmp_path: Path):
    service = _service(tmp_path, HighImpactJupiter())
    preview = asyncio.run(
        service.preview(
            SwapOrderRequest(
                input_mint=SOL,
                output_mint=CATE,
                amount="10000000",
                slippage_bps=100,
            )
        )
    )
    assert preview["priceImpactPct"] == "25"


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
    with pytest.raises(TradingPolicyError, match="状态不可执行"):
        asyncio.run(
            service.execute(
                user_id="user-1",
                wallet_address="wallet-1",
                request_id=order["requestId"],
                signed_transaction="signed-transaction-value-that-is-long-enough",
            )
        )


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
