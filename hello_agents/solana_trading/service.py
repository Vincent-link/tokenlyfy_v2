"""Solana trading application service and policy boundary."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from .jupiter import JupiterClient, JupiterError
from .constants import CORE_MINTS
from .models import DiscoveryCandidate, SolanaToken, SwapOrderRequest
from .risk import assess_token_risk
from .storage import TradeIntentStore


class TradingPolicyError(ValueError):
    pass


class SolanaTradingService:
    def __init__(self, client: JupiterClient, intents: TradeIntentStore) -> None:
        self.client = client
        self.intents = intents
        self.max_order_usd = float(os.getenv("SOLANA_MAX_ORDER_USD", "1000"))

    @property
    def trading_enabled(self) -> bool:
        return os.getenv("SOLANA_TRADING_ENABLED", "1").lower() not in {"0", "false", "no"}

    async def search(self, query: str, *, limit: int = 20) -> List[Dict[str, Any]]:
        raw = await self.client.search_tokens(query)
        out: List[Dict[str, Any]] = []
        for row in raw[: max(1, min(limit, 50))]:
            try:
                token = SolanaToken.from_jupiter(row)
            except (TypeError, ValueError):
                continue
            risk = assess_token_risk(token)
            out.append({**token.model_dump(mode="json"), "risk": risk.model_dump(mode="json")})
        return out

    async def token(self, mint: str) -> SolanaToken:
        rows = await self.client.search_tokens(mint)
        for row in rows:
            if str(row.get("id") or row.get("mint") or "") == mint:
                return SolanaToken.from_jupiter(row)
        raise JupiterError("未找到该 Solana token")

    async def discover(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> List[DiscoveryCandidate]:
        raw = await self.client.category(category, interval, min(max(limit * 4, 20), 100))
        candidates: List[DiscoveryCandidate] = []
        for row in raw:
            try:
                token = SolanaToken.from_jupiter(row)
            except (TypeError, ValueError):
                continue
            risk = assess_token_risk(token)
            if not risk.eligible_for_discovery:
                continue
            rationale = list(risk.reasons[:3])
            stats = token.stats_24h
            volume = _number(stats.get("buyVolume")) + _number(stats.get("sellVolume"))
            if volume > 0:
                rationale.append(f"24h 交易量约 ${volume:,.0f}")
            candidates.append(DiscoveryCandidate(token=token, risk=risk, rationale=rationale))
            if len(candidates) >= limit:
                break
        return candidates

    async def preview(self, request: SwapOrderRequest) -> Dict[str, Any]:
        input_token, output_token = await self._pair_metadata(request)
        assessed_token = self._risk_token(input_token, output_token)
        trade_risk = assess_token_risk(assessed_token)
        quote = await self.client.order(
            input_mint=request.input_mint,
            output_mint=request.output_mint,
            amount=request.amount,
            slippage_bps=request.slippage_bps,
        )
        self._validate_quote(quote)
        return self._preview_payload(
            request,
            input_token,
            output_token,
            trade_risk,
            quote,
        )

    async def create_order(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request: SwapOrderRequest,
    ) -> Dict[str, Any]:
        if not self.trading_enabled:
            raise TradingPolicyError("Solana 交易已由风控开关暂停")
        input_token, output_token = await self._pair_metadata(request)
        order = await self.client.order(
            input_mint=request.input_mint,
            output_mint=request.output_mint,
            amount=request.amount,
            taker=wallet_address,
            slippage_bps=request.slippage_bps,
        )
        self._validate_quote(order)
        transaction = str(order.get("transaction") or "")
        request_id = str(order.get("requestId") or "")
        if not transaction or not request_id:
            detail = order.get("errorMessage") or order.get("errorCode") or "无法生成可签名交易"
            raise TradingPolicyError(str(detail))
        self.intents.create(
            request_id=request_id,
            user_id=user_id,
            wallet_address=wallet_address,
            input_mint=request.input_mint,
            output_mint=request.output_mint,
            amount=request.amount,
            order=order,
        )
        return {
            "requestId": request_id,
            "transaction": transaction,
            "lastValidBlockHeight": order.get("lastValidBlockHeight"),
            "expireAt": order.get("expireAt"),
            "router": order.get("router"),
            "mode": order.get("mode"),
        }

    async def execute(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request_id: str,
        signed_transaction: str,
    ) -> Dict[str, Any]:
        if not self.trading_enabled:
            raise TradingPolicyError("Solana 交易已由风控开关暂停")
        intent = self.intents.get_owned(request_id, user_id, wallet_address)
        if not intent:
            raise TradingPolicyError("交易意图不存在，或不属于当前登录钱包")
        if intent.get("state") != "awaiting_signature":
            raise TradingPolicyError(f"交易当前状态不可执行：{intent.get('state')}")
        if not self.intents.mark_executing(request_id, user_id, wallet_address):
            raise TradingPolicyError("交易已过期或正在执行，请重新获取报价")
        order = intent.get("order") or {}
        try:
            result = await self.client.execute(
                signed_transaction=signed_transaction,
                request_id=request_id,
                last_valid_block_height=order.get("lastValidBlockHeight"),
            )
        except Exception:
            self.intents.finish(
                request_id,
                user_id,
                wallet_address,
                {"status": "Failed", "error": "Jupiter execute request failed"},
            )
            raise
        self.intents.finish(request_id, user_id, wallet_address, result)
        return result

    async def _pair_metadata(self, request: SwapOrderRequest) -> tuple[SolanaToken, SolanaToken]:
        rows = await self.client.search_tokens(f"{request.input_mint},{request.output_mint}")
        tokens: Dict[str, SolanaToken] = {}
        for row in rows:
            try:
                token = SolanaToken.from_jupiter(row)
            except (TypeError, ValueError):
                continue
            tokens[token.mint] = token
        if request.input_mint not in tokens or request.output_mint not in tokens:
            raise TradingPolicyError("无法从可信元数据源解析交易代币")
        return tokens[request.input_mint], tokens[request.output_mint]

    def _validate_quote(self, quote: Dict[str, Any]) -> None:
        if quote.get("errorCode"):
            raise TradingPolicyError(str(quote.get("errorMessage") or quote.get("errorCode")))
        order_usd = _number(quote.get("inUsdValue"))
        if order_usd > self.max_order_usd:
            raise TradingPolicyError(
                f"单笔交易约 ${order_usd:,.2f}，超过单笔风控上限 ${self.max_order_usd:,.2f}"
            )

    @staticmethod
    def _risk_token(input_token: SolanaToken, output_token: SolanaToken) -> SolanaToken:
        """Show the non-core asset's warnings when a user is exiting into a core asset."""
        if output_token.mint in CORE_MINTS and input_token.mint not in CORE_MINTS:
            return input_token
        return output_token

    def _preview_payload(
        self,
        request: SwapOrderRequest,
        input_token: SolanaToken,
        output_token: SolanaToken,
        trade_risk: Any,
        quote: Dict[str, Any],
    ) -> Dict[str, Any]:
        out_amount = str(quote.get("outAmount") or "0")
        min_amount = str(quote.get("otherAmountThreshold") or out_amount)
        platform_fee = quote.get("platformFee") if isinstance(quote.get("platformFee"), dict) else {}
        fee_bps = _integer(quote.get("feeBps"))
        platform_fee_bps = _integer(platform_fee.get("feeBps"))
        referral_configured = bool(getattr(self.client, "referral_enabled", False))
        expected_referral_bps = int(getattr(self.client, "referral_fee_bps", 0) or 0)
        tokenlyfy_fee_bps = (
            platform_fee_bps
            if referral_configured and platform_fee_bps == expected_referral_bps
            else 0
        )
        return {
            "input": {
                "symbol": input_token.symbol,
                "amount": _human(request.amount, input_token.decimals),
                "mint": input_token.mint,
                "decimals": input_token.decimals,
            },
            "output": {
                "symbol": output_token.symbol,
                "amount": _human(out_amount, output_token.decimals),
                "mint": output_token.mint,
                "decimals": output_token.decimals,
            },
            "minimumReceived": f"{_human(min_amount, output_token.decimals)} {output_token.symbol}",
            # Jupiter reports percentage units (0.01 = 0.01%).
            "priceImpactPct": str(_quote_price_impact(quote) or "0"),
            "router": quote.get("router"),
            "mode": quote.get("mode"),
            "feeBps": fee_bps,
            "feePercent": fee_bps / 100,
            "platformFeeBps": platform_fee_bps,
            "platformFeePercent": platform_fee_bps / 100,
            "tokenlyfyFeeConfigured": referral_configured,
            "tokenlyfyFeeApplied": tokenlyfy_fee_bps > 0,
            "tokenlyfyFeeBps": tokenlyfy_fee_bps,
            "tokenlyfyFeePercent": tokenlyfy_fee_bps / 100,
            "feeMint": quote.get("feeMint") or platform_fee.get("feeMint"),
            "risk": trade_risk.model_dump(mode="json"),
            "execution": {
                "inputMint": request.input_mint,
                "outputMint": request.output_mint,
                "amount": request.amount,
                "slippageBps": request.slippage_bps,
            },
        }


def _human(raw: str, decimals: int) -> str:
    value = int(raw or "0") / (10 ** max(0, decimals))
    return f"{value:.9f}".rstrip("0").rstrip(".") or "0"


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _price_impact_percent(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = abs(float(value))
    except (TypeError, ValueError):
        return None
    # Jupiter returns percentage units despite using both `priceImpact` and
    # legacy `priceImpactPct` field names (0.01 means 0.01%).
    return parsed


def _quote_price_impact(quote: Dict[str, Any]) -> Any:
    preferred = quote.get("priceImpact")
    return preferred if preferred is not None else quote.get("priceImpactPct")
