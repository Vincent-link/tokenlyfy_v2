"""Solana trading application service and policy boundary."""

from __future__ import annotations

import asyncio
import copy
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from .jupiter import JupiterClient, JupiterError
from .constants import CORE_MINTS, SOL_MINT
from .models import DiscoveryCandidate, SolanaToken, SwapOrderRequest, TokenRiskAssessment
from .risk import assess_long_tail_execution_risk, assess_token_risk
from .storage import TradeIntentStore
from .errors import (
    TradingPolicyError,
    jupiter_order_error,
    public_error_details,
    public_policy_code,
    public_upstream_code,
    safe_encoded_transaction,
    safe_execution_signature,
    safe_jupiter_router,
    safe_provider_request_id,
    sanitize_execute_result,
    stable_intent_error,
)
from .transaction_validation import validate_signed_transaction
from .semantic_validation import (
    MetisTransactionValidator,
    SIGNATURE_FEE_LAMPORTS,
    TOKEN,
    TOKEN_2022,
    supported_dex_labels,
)
from .capabilities import SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE

_logger = logging.getLogger(__name__)
_BASE58_MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_SEARCH_CACHE_MAX_ENTRIES = 128
_SEARCH_MAX_LIMIT = 50


def _search_cache_key(query: str) -> str:
    cleaned = query.strip()
    if not cleaned:
        return ""
    if _BASE58_MINT_RE.fullmatch(cleaned):
        return cleaned
    return cleaned.lower()


def _log_submission_error(exc: Exception, request_id: str, operation: str, started_at: float) -> None:
    """Keep enough diagnostics to distinguish provider rejection from transport loss.

    Exception messages, provider payloads and signed transaction bytes must
    never enter logs. A submission error still leaves the outcome unknown.
    """
    if isinstance(exc, JupiterError):
        raw_status = exc.status_code
        provider = public_error_details({"provider": exc.provider}).get("provider", "unknown")
        code_label = public_upstream_code(exc.code)
    else:
        raw_status = None
        provider = "unknown"
        code_label = "INTERNAL_ERROR"
    status = raw_status if type(raw_status) is int and 400 <= raw_status <= 599 else None
    _logger.warning(
        "solana_submission_unconfirmed request_id=%s operation=%s provider=%s "
        "code=%s upstream_status=%s exception_type=%s cause_type=%s duration_ms=%s",
        safe_provider_request_id(request_id) or "unknown", operation, provider,
        code_label, status,
        type(exc).__name__, type(exc.__cause__).__name__ if exc.__cause__ else "none",
        round((time.monotonic() - started_at) * 1000),
    )


class SolanaTradingService:
    def __init__(
        self,
        client: JupiterClient,
        intents: TradeIntentStore,
        *,
        transaction_validator: Any = validate_signed_transaction,
        semantic_validation_available: bool = SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE,
        semantic_validator: Any = None,
        coingecko_client: Any = None,
    ) -> None:
        self.client = client
        self.intents = intents
        self._transaction_validator = transaction_validator
        self._semantic_validation_available = bool(semantic_validation_available)
        self._semantic_validator = semantic_validator or MetisTransactionValidator(client)
        self.coingecko_client = coingecko_client
        self.max_order_usd = _positive_config_decimal("SOLANA_MAX_ORDER_USD", "1000")
        self.max_price_impact_pct = _positive_config_decimal(
            "SOLANA_MAX_PRICE_IMPACT_PCT",
            "3",
        )
        self.discovery_cache_ttl_seconds = _non_negative_config_float(
            "SOLANA_DISCOVERY_CACHE_TTL_SECONDS",
            45.0,
        )
        self.discovery_stale_ttl_seconds = max(
            self.discovery_cache_ttl_seconds,
            _non_negative_config_float("SOLANA_DISCOVERY_STALE_TTL_SECONDS", 600.0),
        )
        self.search_cache_ttl_seconds = _non_negative_config_float(
            "SOLANA_SEARCH_CACHE_TTL_SECONDS",
            30.0,
        )
        self._discovery_cache: Dict[
            tuple[str, str, int],
            tuple[float, float, List[DiscoveryCandidate]],
        ] = {}
        self._discovery_inflight: Dict[
            tuple[str, str, int],
            asyncio.Task[tuple[float, float, List[DiscoveryCandidate]]],
        ] = {}
        self._search_cache: Dict[
            str,
            tuple[float, List[Dict[str, Any]]],
        ] = {}
        self._search_inflight: Dict[
            str,
            asyncio.Task[List[Dict[str, Any]]],
        ] = {}

    @property
    def trading_enabled(self) -> bool:
        return self._feature_enabled("SOLANA_TRADING_ENABLED") and self._feature_enabled(
            "SOLANA_TRADE_PIPELINE_V2"
        )

    @staticmethod
    def _feature_enabled(name: str) -> bool:
        # Trading is a real-money capability.  Missing rollout flags must never
        # silently opt a deployment in, including ad-hoc/local deployments that
        # do not run the production configuration validator.
        return os.getenv(name, "0").strip().lower() in {"1", "true", "yes", "on"}

    def _assert_trading_enabled(self) -> None:
        if not self.trading_enabled:
            raise TradingPolicyError(
                "Solana 交易已由风控开关暂停",
                code="TRADING_DISABLED",
                retryable=True,
                http_status=503,
            )

    def _assert_stage_enabled(self, stage: str, env_name: str) -> None:
        if stage != "reconcile":
            self._assert_trading_enabled()
        if not self._feature_enabled(env_name):
            stage_label = {
                "prepare": "准备",
                "submit": "提交",
                "reconcile": "链上核对",
            }.get(stage, stage)
            raise TradingPolicyError(
                f"交易{stage_label}阶段暂时停用，请稍后重试",
                code=f"{stage.upper()}_DISABLED",
                retryable=True,
                http_status=503,
            )

    def _assert_semantic_validation_available(self) -> None:
        """Never submit opaque third-party instructions without an independent verifier."""

        if not self._semantic_validation_available:
            raise TradingPolicyError(
                "交易提交暂不可用：独立交易指令语义校验尚未完成",
                code="SEMANTIC_VALIDATION_UNAVAILABLE",
                retryable=False,
                http_status=503,
            )

    def submission_status(self) -> Dict[str, Any]:
        """Expose the same submission gates before a user opens their wallet."""

        try:
            self._assert_stage_enabled("submit", "SOLANA_SUBMIT_ENABLED")
            self._assert_semantic_validation_available()
        except TradingPolicyError as exc:
            return {"enabled": False, "code": exc.code}
        return {"enabled": True}

    def _assert_wallet_active(self, wallet_address: str) -> None:
        if self.intents.wallet_halted(wallet_address):
            raise TradingPolicyError("该钱包上一笔交易核对异常，已暂停后续交易",
                                     code="WALLET_TRADING_HALTED", http_status=409)

    async def _assert_wallet_active_async(self, wallet_address: str) -> None:
        await asyncio.to_thread(self._assert_wallet_active, wallet_address)

    async def _fetch_search_live(self, query: str, cache_key: str) -> List[Dict[str, Any]]:
        raw = await self.client.search_tokens(query)
        out: List[Dict[str, Any]] = []
        for row in raw[:_SEARCH_MAX_LIMIT]:
            try:
                token = SolanaToken.from_jupiter(row)
            except (TypeError, ValueError):
                continue
            risk = assess_token_risk(token)
            out.append({**token.model_dump(mode="json"), "risk": risk.model_dump(mode="json")})
        if self.search_cache_ttl_seconds > 0 and cache_key:
            if len(self._search_cache) >= _SEARCH_CACHE_MAX_ENTRIES and cache_key not in self._search_cache:
                oldest_key = min(self._search_cache, key=lambda k: self._search_cache[k][0])
                self._search_cache.pop(oldest_key, None)
            self._search_cache[cache_key] = (time.monotonic(), copy.deepcopy(out))
        return out

    async def search(self, query: str, *, limit: int = 20) -> List[Dict[str, Any]]:
        bounded_limit = max(1, min(limit, _SEARCH_MAX_LIMIT))
        cleaned_query = query.strip()
        cache_key = _search_cache_key(cleaned_query)
        if not cache_key:
            return copy.deepcopy((await self._fetch_search_live(query, ""))[:bounded_limit])
        if self.search_cache_ttl_seconds > 0:
            cached = self._search_cache.get(cache_key)
            if cached is not None:
                fetched_mono, rows = cached
                if time.monotonic() - fetched_mono <= self.search_cache_ttl_seconds:
                    return copy.deepcopy(rows[:bounded_limit])

        task = self._search_inflight.get(cache_key)
        if task is None or task.done():
            task = asyncio.create_task(self._fetch_search_live(cleaned_query, cache_key))
            self._search_inflight[cache_key] = task

            def _cleanup_inflight(
                completed: asyncio.Task[List[Dict[str, Any]]],
                key: str = cache_key,
            ) -> None:
                if self._search_inflight.get(key) is completed:
                    self._search_inflight.pop(key, None)
                if not completed.cancelled():
                    completed.exception()

            task.add_done_callback(_cleanup_inflight)

        rows = await asyncio.shield(task)
        return copy.deepcopy(rows[:bounded_limit])

    async def token(self, mint: str) -> SolanaToken:
        rows = await self.client.search_tokens(mint)
        for row in rows:
            if str(row.get("id") or row.get("mint") or "") == mint:
                return SolanaToken.from_jupiter(row)
        raise JupiterError("未找到该 Solana token")

    def get_cached_discovery(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> Optional[Dict[str, Any]]:
        if self.discovery_cache_ttl_seconds <= 0:
            return None
        key = (category, interval, limit)
        entry = self._discovery_cache.get(key)
        if entry is None:
            return None
        fetched_mono, fetched_wall, candidates = entry
        if time.monotonic() - fetched_mono > self.discovery_cache_ttl_seconds:
            return None
        return {
            "candidates": list(candidates),
            "stale": False,
            "cached": True,
            "cached_at": datetime.fromtimestamp(fetched_wall, tz=timezone.utc).isoformat(),
        }

    def has_inflight_discovery(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> bool:
        task = self._discovery_inflight.get((category, interval, limit))
        return task is not None and not task.done()

    def get_stale_discovery(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> Optional[Dict[str, Any]]:
        key = (category, interval, limit)
        entry = self._discovery_cache.get(key)
        if entry is None:
            return None
        fetched_mono, fetched_wall, candidates = entry
        if time.monotonic() - fetched_mono > self.discovery_stale_ttl_seconds:
            return None
        return {
            "candidates": list(candidates),
            "stale": True,
            "cached": True,
            "cached_at": datetime.fromtimestamp(fetched_wall, tz=timezone.utc).isoformat(),
        }

    async def _fetch_discovery_live(
        self,
        *,
        category: str,
        interval: str,
        limit: int,
    ) -> tuple[float, float, List[DiscoveryCandidate]]:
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
        entry = (time.monotonic(), time.time(), candidates)
        key = (category, interval, limit)
        if len(self._discovery_cache) >= 32 and key not in self._discovery_cache:
            oldest_key = min(self._discovery_cache, key=lambda k: self._discovery_cache[k][0])
            self._discovery_cache.pop(oldest_key, None)
        self._discovery_cache[key] = entry
        return entry

    async def discover_with_meta(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> Dict[str, Any]:
        cached = self.get_cached_discovery(
            category=category,
            interval=interval,
            limit=limit,
        )
        if cached is not None:
            return cached
        key = (category, interval, limit)

        task = self._discovery_inflight.get(key)
        if task is None or task.done():
            task = asyncio.create_task(
                self._fetch_discovery_live(category=category, interval=interval, limit=limit)
            )
            self._discovery_inflight[key] = task

            def _cleanup_inflight(
                completed: asyncio.Task[tuple[float, float, List[DiscoveryCandidate]]],
                cache_key: tuple[str, str, int] = key,
            ) -> None:
                if self._discovery_inflight.get(cache_key) is completed:
                    self._discovery_inflight.pop(cache_key, None)
                if not completed.cancelled():
                    completed.exception()

            task.add_done_callback(_cleanup_inflight)

        try:
            _fetched_mono, fetched_wall, candidates = await asyncio.shield(task)
        except JupiterError as exc:
            stale = self.get_stale_discovery(category=category, interval=interval, limit=limit)
            if stale is not None:
                _logger.warning(
                    "solana_discovery_served_stale category=%s interval=%s code=%s",
                    category,
                    interval,
                    exc.code or "UPSTREAM_ERROR",
                )
                return stale
            raise
        return {
            "candidates": list(candidates),
            "stale": False,
            "cached": False,
            "cached_at": datetime.fromtimestamp(fetched_wall, tz=timezone.utc).isoformat(),
        }

    async def discover(
        self,
        *,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 10,
    ) -> List[DiscoveryCandidate]:
        result = await self.discover_with_meta(
            category=category,
            interval=interval,
            limit=limit,
        )
        return result["candidates"]

    async def rpc_call(self, method: str, params: Optional[List[Any]] = None) -> Any:
        """Forward an allowlisted read-only Solana JSON-RPC call via the backend RPC pool."""
        return await self.client.rpc_call(method, params)

    async def preview(
        self,
        request: SwapOrderRequest,
        *,
        wallet_address: str | None = None,
    ) -> Dict[str, Any]:
        self._assert_stage_enabled("prepare", "SOLANA_PREPARE_ENABLED")
        input_token, output_token = await self._pair_metadata(request)
        balance = await self._preflight_input_balance(
            request,
            input_token,
            wallet_address=wallet_address,
        )
        assessed_token = self._risk_token(input_token, output_token)
        trade_risk = assess_token_risk(assessed_token)
        submission = self._pair_submission_status(input_token, output_token)
        check_route = submission["enabled"] and bool(wallet_address)
        costs = None
        if check_route and wallet_address is not None:
            await self._assert_wallet_active_async(wallet_address)
        try:
            quote = await self.client.order(
                input_mint=request.input_mint,
                output_mint=request.output_mint,
                amount=request.amount,
                slippage_bps=request.slippage_bps,
                # A quote without a taker contains no transaction to check. Build and
                # simulate only; previews never persist an intent or expose tx bytes.
                taker=wallet_address if check_route else None,
            )
        except JupiterError as exc:
            if check_route and wallet_address and exc.code == "JUPITER_QUOTES_UNAVAILABLE":
                await self._raise_if_below_base_signature_fee(
                    wallet_address=wallet_address,
                    input_token=input_token,
                    request=request,
                    balance=balance,
                    cause=exc,
                )
            raise
        self._validate_quote(quote, input_asset=input_token.symbol)
        trade_risk, execution_audit = await self._apply_execution_audit(
            request=request,
            input_token=input_token,
            output_token=output_token,
            assessed_token=assessed_token,
            trade_risk=trade_risk,
            quote=quote,
            enforce_block=False,
        )
        if execution_audit is not None and execution_audit.get("verdict") == "block":
            submission = {
                "enabled": False,
                "code": "EXECUTION_RISK_BLOCKED",
                "details": {"route_reason": "execution_risk"},
            }
        if check_route and wallet_address is not None:
            quote, validation, error = await self._review_route_with_fallback(
                request, wallet_address, quote, input_asset=input_token.symbol,
            )
            if error is None and validation is not None:
                costs = self._validated_costs(validation)
            elif error is not None:
                details = public_error_details(error.details)
                submission = {"enabled": False, "code": public_policy_code(error.code), "details": details}
                _logger.warning("solana_preview_route_blocked code=%s reason=%s",
                                submission["code"], details.get("route_reason", "unspecified"))
        elif submission["enabled"]:
            submission = {"enabled": False, "code": "SUBMISSION_WALLET_REQUIRED"}
        return self._preview_payload(
            request,
            input_token,
            output_token,
            trade_risk,
            quote,
            input_balance=balance,
            submission=submission,
            costs=costs,
            execution_audit=execution_audit,
        )

    async def _validate_order_transaction(
        self, request: SwapOrderRequest, wallet_address: str, order: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not safe_encoded_transaction(order.get("transaction")) or not safe_provider_request_id(order.get("requestId")):
            raise TradingPolicyError(
                "Jupiter 暂时未返回可签名交易，请重新获取报价",
                code="TRANSACTION_NOT_READY", details={"provider": "jupiter"}, retryable=True,
            )
        if getattr(self.client, "referral_enabled", False):
            raise TradingPolicyError("暂不支持该费用路由", code="TRANSACTION_ROUTE_UNSUPPORTED",
                                     details={"route_reason": "referral_fee"})
        return await self._semantic_validator.verify(request=request, wallet=wallet_address, order=order)

    async def _review_route_with_fallback(
        self, request: SwapOrderRequest, wallet_address: str, order: Dict[str, Any], *, input_asset: str,
    ) -> tuple[Dict[str, Any], Dict[str, Any] | None, TradingPolicyError | None]:
        """Try at most three unsigned routes within the API's existing deadline.

        A known DEX label can hide a newer, unsupported binary variant. Exclude
        only that step's label, then fully validate a fresh order. This helper
        cannot sign, persist or broadcast; it is never used after submission.
        The returned quote and proof always belong to the same final order.
        """
        excluded: set[str] = set()
        for attempt in range(3):
            try:
                self._validate_quote(order, input_asset=input_asset)
                proof = await self._validate_order_transaction(request, wallet_address, order)
                return order, proof, None
            except TradingPolicyError as exc:
                label = exc.details.get("unsupported_dex")
                can_retry = (
                    exc.code == "TRANSACTION_ROUTE_UNSUPPORTED"
                    and exc.details.get("route_reason") == "dex_variant"
                    and isinstance(label, str) and label in supported_dex_labels()
                    and label not in excluded and attempt < 2
                )
                if not isinstance(label, str) or not can_retry:
                    return order, None, exc
                excluded.add(label)
                _logger.info("solana_route_fallback attempt=%s excluded_dex=%s", attempt + 2, label)
                await self._assert_wallet_active_async(wallet_address)
                try:
                    alternative = await self.client.order(
                        input_mint=request.input_mint, output_mint=request.output_mint,
                        amount=request.amount, taker=wallet_address, slippage_bps=request.slippage_bps,
                        exclude_dexes=tuple(sorted(excluded)),
                    )
                    self._validate_quote(alternative, input_asset=input_asset)
                except (JupiterError, TradingPolicyError) as alternative_error:
                    if alternative_error.code == "JUPITER_QUOTES_UNAVAILABLE":
                        # Keep the last reference quote blocked, never treat it
                        # as executable when no compatible alternative exists.
                        return order, None, exc
                    raise
                order = alternative
        raise AssertionError("route review must return within the attempt limit")

    async def create_order(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request: SwapOrderRequest,
    ) -> Dict[str, Any]:
        """Backward-compatible alias for clients not yet migrated to /swap/prepare."""

        return await self.prepare_order(
            user_id=user_id,
            wallet_address=wallet_address,
            request=request,
        )

    async def prepare_order(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request: SwapOrderRequest,
    ) -> Dict[str, Any]:
        """Create one Jupiter order and return its exact review terms and transaction."""

        self._assert_stage_enabled("prepare", "SOLANA_PREPARE_ENABLED")
        await self._assert_wallet_active_async(wallet_address)
        input_token, output_token = await self._pair_metadata(request)
        balance = await self._preflight_input_balance(
            request,
            input_token,
            wallet_address=wallet_address,
        )
        assessed_token = self._risk_token(input_token, output_token)
        trade_risk = assess_token_risk(assessed_token)
        try:
            order = await self.client.order(
                input_mint=request.input_mint,
                output_mint=request.output_mint,
                amount=request.amount,
                taker=wallet_address,
                slippage_bps=request.slippage_bps,
            )
        except JupiterError as exc:
            if exc.code != "JUPITER_QUOTES_UNAVAILABLE":
                raise
            # Missing routes are not evidence of insufficient SOL. Only a
            # provider balance error or independently calculated cost can say so.
            raise TradingPolicyError(
                "Jupiter 暂时无法为这笔兑换生成可执行报价",
                code="QUOTE_UNAVAILABLE",
                details={"provider": "jupiter"},
                retryable=True,
            ) from exc
        try:
            self._validate_quote(order, input_asset=input_token.symbol)
        except TradingPolicyError as exc:
            if exc.code == "INSUFFICIENT_INPUT_BALANCE" and balance:
                requested_atomic = int(request.amount)
                available_atomic = int(balance.get("availableAtomic") or 0)
                if input_token.mint == SOL_MINT and available_atomic > requested_atomic:
                    raise TradingPolicyError(
                        "SOL 余额不足以同时覆盖兑换数量与交易费用",
                        code="INSUFFICIENT_SOL_RESERVE",
                        details={
                            "asset": "SOL",
                            "requested": _human(request.amount, input_token.decimals),
                            "available": balance.get("available") or "0",
                            "can_adjust_amount": True,
                            "provider": "jupiter",
                        },
                        retryable=False,
                    ) from exc
                exc.details.update({
                    "requested": _human(request.amount, input_token.decimals),
                    "available": balance.get("available") or "0",
                    "suggested_amount": balance.get("available") or "0",
                    "can_adjust_amount": input_token.mint != SOL_MINT,
                })
            if exc.code == "INSUFFICIENT_NATIVE_FEE":
                native_balance = await self._read_wallet_balance(wallet_address, SOL_MINT)
                if native_balance is not None:
                    exc.details.update({
                        "available": _human(str(native_balance), 9),
                        "required_estimate": _fee_estimate_sol(order),
                        "can_adjust_amount": False,
                    })
            raise
        # Prepare fetches a fresh order: an earlier preview never authorizes a
        # different message, even when the requested pair and amount are equal.
        order, validation, error = await self._review_route_with_fallback(
            request, wallet_address, order, input_asset=input_token.symbol,
        )
        if error is not None:
            raise error
        if validation is None:
            raise TradingPolicyError(
                "Jupiter 暂时未返回可签名交易，请重新获取报价",
                code="TRANSACTION_NOT_READY",
                details={"provider": "jupiter"},
                retryable=True,
            )
        trade_risk, execution_audit = await self._apply_execution_audit(
            request=request,
            input_token=input_token,
            output_token=output_token,
            assessed_token=assessed_token,
            trade_risk=trade_risk,
            quote=order,
            enforce_block=True,
        )
        transaction = safe_encoded_transaction(order.get("transaction"))
        request_id = safe_provider_request_id(order.get("requestId"))
        if not transaction or not request_id:
            raise TradingPolicyError(
                "Jupiter 暂时未返回可签名交易，请重新获取报价",
                code="TRANSACTION_NOT_READY",
                details={"provider": "jupiter"},
                retryable=True,
            )
        await asyncio.to_thread(
            self.intents.create,
            request_id=request_id,
            user_id=user_id,
            wallet_address=wallet_address,
            input_mint=request.input_mint,
            output_mint=request.output_mint,
            amount=request.amount,
            order=order,
            input_symbol=input_token.symbol,
            output_symbol=output_token.symbol,
            input_decimals=input_token.decimals,
            output_decimals=output_token.decimals,
            validation=validation,
        )
        preview = self._preview_payload(
            request,
            input_token,
            output_token,
            trade_risk,
            order,
            input_balance=balance,
            costs=self._validated_costs(validation),
            execution_audit=execution_audit,
        )
        return {
            **preview,
            "requestId": request_id,
            "transaction": transaction,
            "validation": self._semantic_validator.summary(validation),
            "lastValidBlockHeight": _safe_nonnegative_int(order.get("lastValidBlockHeight")),
            "expireAt": _safe_expiry(order.get("expireAt")),
            "router": safe_jupiter_router(order.get("router")),
            "mode": _safe_order_mode(order.get("mode")),
            "readiness": {
                "transactionReady": True,
                "gasless": bool(order.get("gasless")),
                "signatureFeeLamports": _safe_nonnegative_int(order.get("signatureFeeLamports")),
                "prioritizationFeeLamports": _safe_nonnegative_int(order.get("prioritizationFeeLamports")),
                "rentFeeLamports": _safe_nonnegative_int(order.get("rentFeeLamports")),
                "feePayer": _safe_solana_address(order.get("feePayer")),
                "rentPayer": _safe_solana_address(order.get("rentPayer")),
            },
        }

    async def execute(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request_id: str,
        signed_transaction: str,
    ) -> Dict[str, Any]:
        self._assert_stage_enabled("submit", "SOLANA_SUBMIT_ENABLED")
        self._assert_semantic_validation_available()
        await self._assert_wallet_active_async(wallet_address)
        intent = await asyncio.to_thread(
            self.intents.get_owned, request_id, user_id, wallet_address
        )
        if not intent:
            raise TradingPolicyError("交易意图不存在，或不属于当前登录钱包")
        if intent.get("state") != "awaiting_signature":
            raise TradingPolicyError(f"交易当前状态不可执行：{intent.get('state')}")
        order = intent.get("order") or {}
        self._semantic_validator.check_record(intent)
        validated = self._transaction_validator(
            str(order.get("transaction") or ""),
            signed_transaction,
            wallet_address,
        )
        if not await asyncio.to_thread(
            self.intents.mark_submitting,
            request_id,
            user_id,
            wallet_address,
            signed_transaction=signed_transaction,
            prepared_message_hash=validated.prepared_message_hash,
            signed_message_hash=validated.signed_message_hash,
            wallet_signature=validated.wallet_signature,
            signature_hint=validated.transaction_signature or "",
        ):
            raise TradingPolicyError("交易已过期或正在执行，请重新获取报价")
        submission_started_at = time.monotonic()
        try:
            result = await self.client.execute(
                signed_transaction=signed_transaction,
                request_id=request_id,
                last_valid_block_height=order.get("lastValidBlockHeight"),
            )
        except Exception as exc:
            _log_submission_error(exc, request_id, "execute", submission_started_at)
            await asyncio.to_thread(
                self.intents.mark_unknown,
                request_id,
                user_id,
                wallet_address,
                error_message="交易提交状态暂时无法确认，请稍后核对",
            )
            raise
        return await asyncio.to_thread(
            self.intents.finish, request_id, user_id, wallet_address, result
        )

    async def recover_submission(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request_id: str,
    ) -> Dict[str, Any]:
        """Recover the exact persisted submission; never construct a new transaction."""

        self._assert_stage_enabled("reconcile", "SOLANA_RECONCILE_ENABLED")

        intent = await asyncio.to_thread(
            self.intents.get_owned, request_id, user_id, wallet_address
        )
        if not intent:
            raise TradingPolicyError("交易意图不存在，或不属于当前登录钱包")
        if intent.get("state") in {"confirmed", "failed", "expired"}:
            return self._public_intent(intent)
        if str(intent.get("signature") or "").strip():
            reconciled = await self.reconcile_intent(
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )
            if reconciled.get("state") != "unknown" or reconciled.get("errorCode") != "signature_not_found":
                return reconciled
            intent = (
                await asyncio.to_thread(
                    self.intents.get_owned, request_id, user_id, wallet_address
                )
                or intent
            )
        signed_transaction = str(intent.get("signed_transaction") or "")
        if signed_transaction:
            self._assert_stage_enabled("submit", "SOLANA_SUBMIT_ENABLED")
            self._assert_semantic_validation_available()
            await self._assert_wallet_active_async(wallet_address)
            try:
                self._semantic_validator.check_record(intent)
            except TradingPolicyError as exc:
                if exc.code == "TRANSACTION_REVIEW_EXPIRED" or not intent.get("validation"):
                    await asyncio.to_thread(
                        self.intents.discard_replay_material,
                        request_id,
                        user_id,
                        wallet_address,
                    )
                raise
            self._transaction_validator(str((intent.get("order") or {}).get("transaction") or ""),
                                        signed_transaction, wallet_address)
        if not signed_transaction:
            return self._public_intent(intent)
        if not await asyncio.to_thread(
            self.intents.mark_submission_retry,
            request_id,
            user_id,
            wallet_address,
        ):
            # Exhaustion erases replay material but leaves the original outcome
            # unresolved. Return fresh state so read-only reconciliation continues.
            return await asyncio.to_thread(
                self.intent_status,
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )
        order = intent.get("order") or {}
        submission_started_at = time.monotonic()
        try:
            result = await self.client.execute(
                signed_transaction=signed_transaction,
                request_id=request_id,
                last_valid_block_height=order.get("lastValidBlockHeight"),
            )
        except Exception as exc:
            _log_submission_error(exc, request_id, "recover", submission_started_at)
            await asyncio.to_thread(
                self.intents.mark_unknown,
                request_id,
                user_id,
                wallet_address,
                error_message="交易恢复状态暂时无法确认，请稍后核对",
            )
            return await asyncio.to_thread(
                self.intent_status,
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )
        safe_result = await asyncio.to_thread(
            self.intents.finish, request_id, user_id, wallet_address, result
        )
        if str(safe_result.get("signature") or "").strip():
            return await self.reconcile_intent(
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )
        return await asyncio.to_thread(
            self.intent_status,
            user_id=user_id,
            wallet_address=wallet_address,
            request_id=request_id,
        )

    def intent_status(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request_id: str,
    ) -> Dict[str, Any]:
        intent = self.intents.get_owned(request_id, user_id, wallet_address)
        if not intent:
            raise TradingPolicyError("交易意图不存在，或不属于当前登录钱包")
        return self._public_intent(intent)

    def list_intents(
        self,
        *,
        user_id: str,
        wallet_address: str,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        return [
            self._public_intent(intent)
            for intent in self.intents.list_owned(user_id, wallet_address, limit=limit)
        ]

    async def reconcile_intent(
        self,
        *,
        user_id: str,
        wallet_address: str,
        request_id: str,
    ) -> Dict[str, Any]:
        self._assert_stage_enabled("reconcile", "SOLANA_RECONCILE_ENABLED")
        intent = await asyncio.to_thread(
            self.intents.get_owned, request_id, user_id, wallet_address
        )
        if not intent:
            raise TradingPolicyError("交易意图不存在，或不属于当前登录钱包")
        if intent.get("state") in {"confirmed", "failed", "expired"}:
            return self._public_intent(intent)
        signature = str(intent.get("signature") or "").strip()
        if not signature:
            await asyncio.to_thread(
                self.intents.mark_unknown,
                request_id,
                user_id,
                wallet_address,
                error_code="signature_unavailable",
                error_message="尚未取得链上签名，无法自动确认是否广播",
                respect_lease=True,
            )
            return await asyncio.to_thread(
                self.intent_status,
                user_id=user_id,
                wallet_address=wallet_address,
                request_id=request_id,
            )

        chain_status = await self.client.signature_status(signature)
        raw_execute = intent.get("execute")
        previous: Dict[str, Any] = raw_execute if isinstance(raw_execute, dict) else {}
        if chain_status is None:
            order = intent.get("order") or {}
            expired_slot = await self.client.expired_blockhash_slot(
                str(order.get("transaction") or ""), order.get("lastValidBlockHeight"),
            )
            if expired_slot is not None:
                # Close the race with a late confirmation. Stale/malformed RPC
                # responses raise instead of unlocking a potentially live swap.
                chain_status = await self.client.signature_status(signature, min_context_slot=expired_slot)
                if chain_status is None:
                    await asyncio.to_thread(
                        self.intents.mark_expired_unlanded,
                        request_id,
                        user_id,
                        wallet_address,
                        signature=signature,
                    )
                    return await asyncio.to_thread(
                        self.intent_status,
                        user_id=user_id,
                        wallet_address=wallet_address,
                        request_id=request_id,
                    )
        if chain_status is None:
            await asyncio.to_thread(
                self.intents.mark_unknown,
                request_id,
                user_id,
                wallet_address,
                error_code="signature_not_found",
                error_message="链上暂未找到该签名，请稍后再次核对",
                respect_lease=True,
            )
        elif chain_status.get("err") is not None:
            await asyncio.to_thread(
                self.intents.finish,
                request_id,
                user_id,
                wallet_address,
                {**previous, "status": "Failed", "signature": signature},
                chain_failure=True,
            )
        elif str(chain_status.get("confirmationStatus") or "").lower() in {"confirmed", "finalized"}:
            confirmation_status = str(chain_status.get("confirmationStatus") or "confirmed").lower()
            if not intent.get("validation"):
                await asyncio.to_thread(
                    self.intents.mark_unknown,
                    request_id,
                    user_id,
                    wallet_address,
                    error_code="transaction_review_missing",
                    error_message="旧交易缺少独立审核记录，需要人工核对",
                    respect_lease=True,
                )
                return await asyncio.to_thread(
                    self.intent_status,
                    user_id=user_id,
                    wallet_address=wallet_address,
                    request_id=request_id,
                )
            try:
                verified = await self._semantic_validator.verify_confirmed(intent)
            except TradingPolicyError:
                await asyncio.to_thread(
                    self.intents.halt_wallet, wallet_address, request_id
                )
                raise TradingPolicyError("链上交易结果与审核内容不符，已暂停该钱包的后续交易",
                                         code="WALLET_TRADING_HALTED", http_status=409)
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                # Transient malformed RPC getTransaction payload must not permanently
                # halt a healthy wallet; mark inconclusive and retry later.
                _log_submission_error(exc, request_id, "verify_confirmed", time.monotonic())
                await asyncio.to_thread(
                    self.intents.mark_unknown,
                    request_id,
                    user_id,
                    wallet_address,
                    error_code="verification_inconclusive",
                    error_message="链上交易明细校验暂未完成，请稍后重试",
                    respect_lease=True,
                )
                return await asyncio.to_thread(
                    self.intent_status,
                    user_id=user_id,
                    wallet_address=wallet_address,
                    request_id=request_id,
                )
            if not verified:
                return self._public_intent(intent)
            await asyncio.to_thread(
                self.intents.mark_confirmed,
                request_id,
                user_id,
                wallet_address,
                signature=signature,
                confirmation_status=confirmation_status,
                result={**previous, "status": "Success", "signature": signature},
            )
        else:
            await asyncio.to_thread(
                self.intents.finish,
                request_id,
                user_id,
                wallet_address,
                {**previous, "status": "Pending", "signature": signature},
            )
        return await asyncio.to_thread(
            self.intent_status,
            user_id=user_id,
            wallet_address=wallet_address,
            request_id=request_id,
        )

    @staticmethod
    def _public_intent(intent: Dict[str, Any]) -> Dict[str, Any]:
        execute = sanitize_execute_result(intent.get("execute"))
        error_code = None
        error_message = None
        if intent.get("error_code") or intent.get("error_message"):
            error_code, error_message = stable_intent_error(intent.get("error_code"))
        return {
            "requestId": safe_provider_request_id(intent.get("request_id")),
            "state": intent.get("state"),
            "inputMint": intent.get("input_mint"),
            "outputMint": intent.get("output_mint"),
            "amount": intent.get("amount"),
            "inputSymbol": intent.get("input_symbol"),
            "outputSymbol": intent.get("output_symbol"),
            "signature": safe_execution_signature(intent.get("signature")),
            "status": execute.get("status"),
            "totalInputAmount": execute.get("totalInputAmount"),
            "totalOutputAmount": execute.get("totalOutputAmount"),
            "errorCode": error_code,
            "error": error_message,
            "createdAt": intent.get("created_at"),
            "expiresAt": intent.get("expires_at"),
            "submittedAt": intent.get("submitted_at"),
            "confirmedAt": intent.get("confirmed_at"),
            "lastCheckedAt": intent.get("last_checked_at"),
            "attemptCount": intent.get("attempt_count"),
            "version": intent.get("version"),
        }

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

    def _validate_quote(self, quote: Dict[str, Any], *, input_asset: str = "") -> None:
        if quote.get("errorCode"):
            raise jupiter_order_error(quote, input_asset=input_asset)
        try:
            order_usd = _finite_decimal(quote.get("inUsdValue"), positive=True)
        except ValueError as exc:
            raise TradingPolicyError(
                "Jupiter 报价缺少有效的美元输入金额，请重新报价",
                code="INVALID_QUOTE_USD_VALUE",
                details={"provider": "jupiter"},
                retryable=True,
            ) from exc
        if order_usd > self.max_order_usd:
            raise TradingPolicyError(
                f"单笔交易约 ${order_usd:,.2f}，超过单笔风控上限 ${self.max_order_usd:,.2f}",
                code="ORDER_VALUE_LIMIT_EXCEEDED",
                details={
                    "order_usd": _decimal_text(order_usd),
                    "max_order_usd": _decimal_text(self.max_order_usd),
                },
            )
        out_usd_raw = quote.get("outUsdValue")
        if out_usd_raw is not None and out_usd_raw != "":
            try:
                out_usd = _finite_decimal(out_usd_raw, positive=False)
            except ValueError as exc:
                raise TradingPolicyError(
                    "Jupiter 报价返回无效的输出美元估值，请重新报价",
                    code="INVALID_QUOTE_USD_VALUE",
                    details={"provider": "jupiter"},
                    retryable=True,
                ) from exc
            if order_usd >= Decimal("10") and out_usd <= Decimal("0"):
                raise TradingPolicyError(
                    "Jupiter 报价输出估值为零，请重新核对报价后再继续",
                    code="INVALID_QUOTE_USD_VALUE",
                    details={"provider": "jupiter"},
                    retryable=True,
                )
        try:
            price_impact = abs(
                _finite_decimal(_quote_price_impact(quote), positive=False)
            )
        except ValueError as exc:
            raise TradingPolicyError(
                "Jupiter 报价缺少有效的价格影响，请重新报价",
                code="INVALID_QUOTE_PRICE_IMPACT",
                details={"provider": "jupiter"},
                retryable=True,
            ) from exc
        if price_impact > self.max_price_impact_pct:
            raise TradingPolicyError(
                (
                    f"报价价格影响为 {price_impact}% ，超过风控上限 "
                    f"{self.max_price_impact_pct}%"
                ),
                code="PRICE_IMPACT_TOO_HIGH",
                details={
                    "price_impact_pct": _decimal_text(price_impact),
                    "max_price_impact_pct": _decimal_text(self.max_price_impact_pct),
                },
                retryable=True,
            )

    async def _read_wallet_balance(self, wallet_address: str, mint: str) -> int | None:
        reader = getattr(self.client, "wallet_balance_atomic", None)
        if not callable(reader):
            return None
        try:
            return max(0, int(await reader(wallet_address, mint)))
        except (JupiterError, TypeError, ValueError):
            # Balance preflight must improve recovery without turning a healthy
            # Jupiter quote into an outage when the auxiliary RPC is degraded.
            return None

    async def _preflight_input_balance(
        self,
        request: SwapOrderRequest,
        input_token: SolanaToken,
        *,
        wallet_address: str | None,
    ) -> Dict[str, Any] | None:
        if not wallet_address:
            return None
        available_atomic = await self._read_wallet_balance(wallet_address, input_token.mint)
        if available_atomic is None:
            return None
        requested_atomic = int(request.amount)
        available = _human(str(available_atomic), input_token.decimals)
        requested = _human(request.amount, input_token.decimals)
        if requested_atomic > available_atomic:
            raise TradingPolicyError(
                f"{input_token.symbol} 余额不足",
                code="INSUFFICIENT_INPUT_BALANCE",
                details={
                    "asset": input_token.symbol,
                    "requested": requested,
                    "available": available,
                    "suggested_amount": available,
                    "can_adjust_amount": input_token.mint != SOL_MINT,
                },
            )
        return {
            "asset": input_token.symbol,
            "available": available,
            "availableAtomic": str(available_atomic),
        }

    async def _raise_if_below_base_signature_fee(
        self,
        *,
        wallet_address: str,
        input_token: SolanaToken,
        request: SwapOrderRequest,
        balance: Dict[str, Any] | None,
        cause: Exception,
    ) -> None:
        """Surface verified on-chain SOL shortfall below Solana's base signature fee.

        Only triggers when live RPC confirms the wallet cannot even pay the
        protocol-mandated 1-signature base fee (5,000 lamports), avoiding
        false positives on genuinely illiquid pairs.
        """
        if input_token.mint == SOL_MINT and balance:
            available_atomic = int(balance.get("availableAtomic") or 0)
            requested_atomic = int(request.amount)
            if available_atomic - requested_atomic < SIGNATURE_FEE_LAMPORTS:
                raise TradingPolicyError(
                    "SOL 余额不足以同时覆盖兑换数量与交易费用",
                    code="INSUFFICIENT_SOL_RESERVE",
                    details={
                        "asset": "SOL",
                        "requested": _human(request.amount, input_token.decimals),
                        "available": balance.get("available") or "0",
                        "required_estimate": _human(
                            str(requested_atomic + SIGNATURE_FEE_LAMPORTS), 9
                        ),
                        "can_adjust_amount": True,
                        "provider": "solana_rpc",
                    },
                    retryable=False,
                ) from cause
            return
        native_lamports = await self._read_wallet_balance(wallet_address, SOL_MINT)
        if native_lamports is not None and native_lamports < SIGNATURE_FEE_LAMPORTS:
            raise TradingPolicyError(
                "SOL 余额不足以支付本次网络费",
                code="INSUFFICIENT_NATIVE_FEE",
                details={
                    "asset": "SOL",
                    "available": _human(str(native_lamports), 9),
                    "required_estimate": _human(str(SIGNATURE_FEE_LAMPORTS), 9),
                    "can_adjust_amount": False,
                    "provider": "solana_rpc",
                },
                retryable=False,
            ) from cause

    async def _apply_execution_audit(
        self,
        *,
        request: SwapOrderRequest,
        input_token: SolanaToken,
        output_token: SolanaToken,
        assessed_token: SolanaToken,
        trade_risk: TokenRiskAssessment,
        quote: Dict[str, Any],
        enforce_block: bool,
    ) -> tuple[TokenRiskAssessment, Dict[str, Any] | None]:
        """Run optional CoinGecko long-tail execution audit for non-core pairs."""
        if self.coingecko_client is None or assessed_token.mint in CORE_MINTS:
            return trade_risk, None

        from hello_agents.coingecko.execution_audit import audit_execution_quality

        async def _audit_fetch():
            bundle = await self.coingecko_client.fetch_solana_market_bundle(
                assessed_token.mint
            )
            cg_input = (
                bundle[0]
                if assessed_token.mint == input_token.mint
                else await self.coingecko_client.fetch_token(input_token.mint)
            )
            return bundle, cg_input

        try:
            (token, pools, security, ohlcv), cg_input = await asyncio.wait_for(
                _audit_fetch(),
                timeout=4.0,
            )
            audit_quote = quote if assessed_token.mint == output_token.mint else None
            audit = audit_execution_quality(
                input_mint=request.input_mint,
                output_mint=request.output_mint,
                amount_ui=_human(request.amount, input_token.decimals),
                amount_atomic=request.amount,
                input_price_usd=getattr(cg_input, "price_usd", None),
                token=token,
                pools=pools,
                security=security,
                ohlcv_24h=ohlcv,
                jupiter_quote=audit_quote,
                source_mode=getattr(self.coingecko_client, "source_mode", "live_geckoterminal"),
            )
            cg_risk = assess_long_tail_execution_risk(audit)
        except Exception as exc:
            _logger.warning(
                "coingecko_execution_audit_failed exception_type=%s",
                type(exc).__name__,
            )
            if (
                enforce_block
                and os.getenv("EXECUTION_AUDIT_FAIL_CLOSED", "").strip().lower()
                in {"1", "true", "yes"}
            ):
                raise TradingPolicyError(
                    "执行质量审计暂不可用，请稍后重试",
                    code="EXECUTION_AUDIT_UNAVAILABLE",
                    retryable=True,
                ) from exc
            return trade_risk, None

        severity = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        worse_level = (
            cg_risk.level
            if severity.get(cg_risk.level, 0) > severity.get(trade_risk.level, 0)
            else trade_risk.level
        )
        merged_risk = TokenRiskAssessment(
            score=min(trade_risk.score, cg_risk.score),
            level=worse_level,
            eligible_for_discovery=trade_risk.eligible_for_discovery and cg_risk.eligible_for_discovery,
            eligible_for_swap=trade_risk.eligible_for_swap and cg_risk.eligible_for_swap,
            reasons=list(dict.fromkeys([*trade_risk.reasons, *cg_risk.reasons])),
            warnings=list(dict.fromkeys([*trade_risk.warnings, *cg_risk.warnings])),
            metrics={**trade_risk.metrics, "execution_audit": cg_risk.metrics},
        )
        audit_payload = audit.model_dump(mode="json")
        if enforce_block and audit.verdict == "block":
            raise TradingPolicyError(
                "长尾执行风险过高，已由 CoinGecko Execution Guard 拦截",
                code="EXECUTION_RISK_BLOCKED",
                details={
                    "verdict": audit.verdict,
                    "score": audit.score,
                    "route_reason": "execution_risk",
                    "blockers": list(audit.blockers[:3]),
                },
                retryable=False,
            )
        return merged_risk, audit_payload

    @staticmethod
    def _risk_token(input_token: SolanaToken, output_token: SolanaToken) -> SolanaToken:
        """Show the non-core asset's warnings when a user is exiting into a core asset."""
        if output_token.mint in CORE_MINTS and input_token.mint not in CORE_MINTS:
            return input_token
        return output_token

    def _pair_submission_status(self, input_token: SolanaToken, output_token: SolanaToken) -> Dict[str, Any]:
        submission = self.submission_status()
        if not submission["enabled"]:
            return submission
        reason = None
        if any(token.token_program and token.token_program not in (TOKEN, TOKEN_2022) for token in (input_token, output_token)):
            reason = "token_program"
        elif getattr(self.client, "referral_enabled", False):
            reason = "referral_fee"
        if reason:
            return {"enabled": False, "code": "TRANSACTION_ROUTE_UNSUPPORTED",
                    "details": {"route_reason": reason}}
        return submission

    def _preview_payload(
        self,
        request: SwapOrderRequest,
        input_token: SolanaToken,
        output_token: SolanaToken,
        trade_risk: Any,
        quote: Dict[str, Any],
        input_balance: Dict[str, Any] | None = None,
        submission: Dict[str, Any] | None = None,
        costs: Dict[str, Any] | None = None,
        execution_audit: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        out_amount = str(quote.get("outAmount") or "0")
        min_amount = str(quote.get("otherAmountThreshold") or out_amount)
        raw_platform_fee = quote.get("platformFee")
        platform_fee: Dict[str, Any] = (
            raw_platform_fee if isinstance(raw_platform_fee, dict) else {}
        )
        fee_bps = _integer(quote.get("feeBps"))
        platform_fee_bps = _integer(platform_fee.get("feeBps"))
        referral_configured = bool(getattr(self.client, "referral_enabled", False))
        expected_referral_bps = int(getattr(self.client, "referral_fee_bps", 0) or 0)
        tokenlyfy_fee_bps = (
            platform_fee_bps
            if referral_configured and platform_fee_bps == expected_referral_bps
            else 0
        )
        if submission is None:
            submission = self._pair_submission_status(input_token, output_token)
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
            "router": safe_jupiter_router(quote.get("router")),
            "mode": _safe_order_mode(quote.get("mode")),
            "feeBps": fee_bps,
            "feePercent": fee_bps / 100,
            "platformFeeBps": platform_fee_bps,
            "platformFeePercent": platform_fee_bps / 100,
            "tokenlyfyFeeConfigured": referral_configured,
            "tokenlyfyFeeApplied": tokenlyfy_fee_bps > 0,
            "tokenlyfyFeeBps": tokenlyfy_fee_bps,
            "tokenlyfyFeePercent": tokenlyfy_fee_bps / 100,
            "feeMint": _safe_fee_mint(
                quote.get("feeMint") or platform_fee.get("feeMint"),
                input_token.mint,
                output_token.mint,
            ),
            "risk": trade_risk.model_dump(mode="json"),
            "inputBalance": input_balance,
            "submission": submission,
            **({"costs": costs} if costs is not None else {}),
            **({"executionAudit": execution_audit} if execution_audit is not None else {}),
            "execution": {
                "inputMint": request.input_mint,
                "outputMint": request.output_mint,
                "amount": request.amount,
                "slippageBps": request.slippage_bps,
            },
        }

    def _validated_costs(self, validation: Dict[str, Any]) -> Dict[str, Any]:
        """Display-only amounts; previews never expose a reusable signing proof."""
        summary = self._semantic_validator.summary(validation)
        return {key: summary[key] for key in (
            "networkFeeLamports", "accountRentLamports", "refundableRentLamports",
            "existingWrappedSolLamports", "requiredSolLamports",
        ) if key in summary}


def _human(raw: str, decimals: int) -> str:
    value = Decimal(int(raw or "0")) / (Decimal(10) ** max(0, decimals))
    text = format(value, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def _safe_nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if 0 <= parsed <= 2**63 - 1 else None


def _safe_order_mode(value: Any) -> str | None:
    mode = str(value or "").strip().lower()
    return mode if mode in {"auto", "manual", "ultra"} else None


def _safe_solana_address(value: Any) -> str | None:
    address = str(value or "").strip()
    if 32 <= len(address) <= 44 and all(
        char in "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
        for char in address
    ):
        return address
    return None


def _safe_fee_mint(value: Any, input_mint: str, output_mint: str) -> str | None:
    mint = str(value or "").strip()
    return mint if mint in {input_mint, output_mint} else None


def _safe_expiry(value: Any) -> str | None:
    expiry = str(value or "").strip()
    if not expiry or len(expiry) > 40:
        return None
    try:
        # Jupiter uses RFC3339; normalise the trailing Z for fromisoformat.
        from datetime import datetime

        datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return expiry


def _fee_estimate_sol(order: Dict[str, Any]) -> str | None:
    lamports = sum(
        _integer(order.get(field))
        for field in ("signatureFeeLamports", "prioritizationFeeLamports", "rentFeeLamports")
    )
    return _human(str(lamports), 9) if lamports else None


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _finite_decimal(value: Any, *, positive: bool) -> Decimal:
    """Parse external numeric data without accepting NaN or infinities."""

    if value is None or isinstance(value, bool):
        raise ValueError("missing decimal value")
    text = str(value).strip()
    if not text:
        raise ValueError("missing decimal value")
    try:
        parsed = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("invalid decimal value") from exc
    if not parsed.is_finite():
        raise ValueError("decimal value must be finite")
    if positive and parsed <= 0:
        raise ValueError("decimal value must be positive")
    return parsed


def _positive_config_decimal(name: str, default: str) -> Decimal:
    try:
        return _finite_decimal(os.getenv(name, default), positive=True)
    except ValueError as exc:
        raise ValueError(f"{name} 必须配置为有限正数") from exc


def _non_negative_config_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        parsed = float(raw.strip())
    except ValueError:
        return default
    if not math.isfinite(parsed) or parsed < 0:
        return default
    return parsed


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _price_impact_percent(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = abs(_finite_decimal(value, positive=False))
    except ValueError:
        return None
    # Jupiter returns percentage units despite using both `priceImpact` and
    # legacy `priceImpactPct` field names (0.01 means 0.01%).
    return float(parsed)


def _quote_price_impact(quote: Dict[str, Any]) -> Any:
    preferred = quote.get("priceImpact")
    return preferred if preferred is not None else quote.get("priceImpactPct")
