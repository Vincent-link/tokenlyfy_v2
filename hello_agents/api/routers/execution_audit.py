"""Read-only CoinGecko x Solana pre-trade execution quality audit HTTP routes.

Designed to work with zero wallet connection required (paper / read-only mode)
so users and evaluators can audit any Solana long-tail swap before signing.
"""

from __future__ import annotations

import asyncio
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

import hello_agents.api.chat_runtime as chat_runtime_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.rate_limit import allow_rate_limit
from hello_agents.api.schemas import (
    ExecutionAuditPresetsResponse,
    ExecutionAuditResponse,
)
from hello_agents.coingecko import (
    ATTRIBUTION_TEXT,
    CoinGeckoError,
    CoinGeckoOnchainClient,
    HACKATHON_PRESETS,
    audit_execution_quality,
    build_thin_pool_trap_replay,
)
from hello_agents.coingecko.execution_audit import SOL_MINT
from hello_agents.solana_trading.risk import assess_long_tail_execution_risk

logger = logging.getLogger(__name__)
_MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def build(services: ApplicationServices) -> APIRouter:
    router = APIRouter(prefix="/solana/execution-audit", tags=["solana-execution-audit"])

    def _client() -> CoinGeckoOnchainClient:
        existing = getattr(services, "coingecko_client", None)
        if isinstance(existing, CoinGeckoOnchainClient):
            return existing
        created = CoinGeckoOnchainClient()
        services.coingecko_client = created
        return created

    @router.get(
        "/presets",
        responses={200: {"model": ExecutionAuditPresetsResponse}},
    )
    async def list_execution_audit_presets() -> JSONResponse:
        return JSONResponse(
            content={
                "ok": True,
                "attribution": ATTRIBUTION_TEXT,
                "presets": HACKATHON_PRESETS,
            }
        )

    @router.get(
        "",
        responses={200: {"model": ExecutionAuditResponse}},
    )
    async def run_execution_audit(
        request: Request,
        output_mint: str = Query(..., min_length=32, max_length=44),
        input_mint: str = Query(SOL_MINT, min_length=32, max_length=44),
        amount: str = Query("2", min_length=1, max_length=32),
        scenario: Optional[str] = Query(None),
        include_jupiter: bool = Query(True),
    ) -> JSONResponse:
        ip = chat_runtime_module.client_ip_for_rate_limit(request, services.chat_runtime)
        allowed = await allow_rate_limit(
            services.rate_limiter,
            f"execution-audit:ip:{ip}",
            limit=30,
            window_seconds=60,
        )
        if not allowed:
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": "60"},
                content={
                    "ok": False,
                    "code": "EXECUTION_AUDIT_RATE_LIMITED",
                    "error": "Too many execution audit requests. Please retry shortly.",
                },
            )

        amount_text = amount.strip()
        try:
            amount_dec = Decimal(amount_text)
            if not amount_dec.is_finite() or amount_dec <= 0 or amount_dec > Decimal("1000000000"):
                raise ValueError("out of range")
        except (InvalidOperation, ValueError):
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "code": "INVALID_AMOUNT",
                    "error": "amount must be a positive finite decimal number.",
                },
            )

        scenario_norm = (scenario or "").strip().lower()
        if scenario_norm == "thin_pool_trap":
            audit = build_thin_pool_trap_replay(amount_ui=amount_text)
            payload = audit.model_dump(mode="json")
            payload["risk_assessment"] = assess_long_tail_execution_risk(audit).model_dump(
                mode="json"
            )
            return JSONResponse(headers={"Cache-Control": "no-store"}, content=payload)

        out_mint = output_mint.strip()
        in_mint = input_mint.strip()
        if not _MINT_RE.match(out_mint) or not _MINT_RE.match(in_mint):
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "code": "INVALID_MINT",
                    "error": "input_mint and output_mint must be valid Solana Base58 mint addresses.",
                },
            )
        if out_mint == in_mint:
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "code": "IDENTICAL_MINTS",
                    "error": "input_mint and output_mint must differ.",
                },
            )

        cg_client = _client()
        try:
            (token, pools, security, ohlcv), input_token = await asyncio.gather(
                cg_client.fetch_solana_market_bundle(out_mint),
                cg_client.fetch_token(in_mint),
            )
        except CoinGeckoError as exc:
            status = 404 if exc.status_code == 404 else (429 if exc.status_code == 429 else 502)
            return JSONResponse(
                status_code=status,
                content={"ok": False, "code": exc.code, "error": str(exc)},
            )

        amount_atomic = str(int(amount_dec * (Decimal(10) ** input_token.decimals)))
        if int(amount_atomic) <= 0:
            return JSONResponse(
                status_code=400,
                content={
                    "ok": False,
                    "code": "AMOUNT_TOO_SMALL",
                    "error": "amount is smaller than 1 atomic unit of the input token.",
                },
            )

        jupiter_quote: Optional[Dict[str, Any]] = None
        jupiter_note: Optional[str] = None
        if include_jupiter and getattr(services, "solana_trading", None) is not None:
            try:
                jupiter_quote = await asyncio.wait_for(
                    services.solana_trading.client.order(
                        input_mint=in_mint,
                        output_mint=out_mint,
                        amount=amount_atomic,
                    ),
                    timeout=4.0,
                )
            except Exception as exc:
                # Best-effort cross-check: keep CoinGecko onchain liquidity, OHLCV,
                # and security audit functional even when JUPITER_API_KEY is unset.
                jupiter_note = type(exc).__name__
                logger.info("execution_audit_jupiter_optional_skip: %s", jupiter_note)

        audit = audit_execution_quality(
            input_mint=in_mint,
            output_mint=out_mint,
            amount_ui=amount_text,
            amount_atomic=amount_atomic,
            input_price_usd=input_token.price_usd,
            token=token,
            pools=pools,
            security=security,
            ohlcv_24h=ohlcv,
            jupiter_quote=jupiter_quote,
            source_mode=cg_client.source_mode,
        )
        payload = audit.model_dump(mode="json")
        if payload.get("jupiter_quote_summary") is None and jupiter_note:
            payload["jupiter_quote_summary"] = {
                "checked_with_jupiter": False,
                "reason": "Jupiter live quote unavailable in read-only env; audited via CoinGecko Onchain telemetry.",
            }
        payload["risk_assessment"] = assess_long_tail_execution_risk(audit).model_dump(
            mode="json"
        )
        return JSONResponse(headers={"Cache-Control": "no-store"}, content=payload)

    return router
