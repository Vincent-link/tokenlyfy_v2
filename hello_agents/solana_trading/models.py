"""Typed contracts for the Solana trading assistant boundary."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SolanaToken(BaseModel):
    """Normalised Jupiter Tokens V2 metadata used by UI, policy and tools."""

    model_config = ConfigDict(extra="allow")

    mint: str
    symbol: str
    name: str
    decimals: int = Field(ge=0, le=18)
    logo_uri: str = ""
    token_program: str = ""
    holder_count: Optional[int] = Field(default=None, ge=0)
    organic_score: Optional[float] = Field(default=None, ge=0, le=100)
    organic_score_label: str = ""
    verified: bool = False
    tags: List[str] = Field(default_factory=list)
    liquidity_usd: Optional[float] = Field(default=None, ge=0)
    market_cap_usd: Optional[float] = Field(default=None, ge=0)
    price_usd: Optional[float] = Field(default=None, ge=0)
    first_pool_at: Optional[datetime] = None
    mint_authority_disabled: Optional[bool] = None
    freeze_authority_disabled: Optional[bool] = None
    top_holders_percentage: Optional[float] = Field(default=None, ge=0, le=100)
    stats_24h: Dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_jupiter(cls, raw: Dict[str, Any]) -> "SolanaToken":
        raw_audit = raw.get("audit")
        audit: Dict[str, Any] = raw_audit if isinstance(raw_audit, dict) else {}
        raw_first_pool = raw.get("firstPool")
        first_pool: Dict[str, Any] = raw_first_pool if isinstance(raw_first_pool, dict) else {}
        raw_stats_24h = raw.get("stats24h")
        stats_24h: Dict[str, Any] = raw_stats_24h if isinstance(raw_stats_24h, dict) else {}
        return cls(
            mint=str(raw.get("id") or raw.get("mint") or "").strip(),
            symbol=str(raw.get("symbol") or "").strip(),
            name=str(raw.get("name") or raw.get("symbol") or "").strip(),
            decimals=int(raw.get("decimals") or 0),
            logo_uri=str(raw.get("icon") or raw.get("logoURI") or raw.get("logo_uri") or ""),
            token_program=str(raw.get("tokenProgram") or ""),
            holder_count=_optional_int(raw.get("holderCount")),
            organic_score=_optional_float(raw.get("organicScore")),
            organic_score_label=str(raw.get("organicScoreLabel") or ""),
            verified=bool(raw.get("isVerified") or "verified" in (raw.get("tags") or [])),
            tags=[str(tag) for tag in (raw.get("tags") or [])],
            liquidity_usd=_optional_float(raw.get("liquidity")),
            market_cap_usd=_optional_float(raw.get("mcap")),
            price_usd=_optional_float(raw.get("usdPrice")),
            first_pool_at=first_pool.get("createdAt") or None,
            mint_authority_disabled=_optional_bool(audit.get("mintAuthorityDisabled")),
            freeze_authority_disabled=_optional_bool(audit.get("freezeAuthorityDisabled")),
            top_holders_percentage=_optional_float(audit.get("topHoldersPercentage")),
            stats_24h=stats_24h,
        )

    @field_validator("mint", "symbol", "name")
    @classmethod
    def _required_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("token metadata is missing a required field")
        return value.strip()


class TokenRiskAssessment(BaseModel):
    """Technical data-quality/risk result; final trading admission is separate."""

    score: int = Field(ge=0, le=100)
    level: Literal["low", "medium", "high", "critical"]
    eligible_for_discovery: bool
    eligible_for_swap: bool
    reasons: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    metrics: Dict[str, Any] = Field(default_factory=dict)


class DiscoveryCandidate(BaseModel):
    token: SolanaToken
    risk: TokenRiskAssessment
    rationale: List[str] = Field(default_factory=list)


class TradeAction(BaseModel):
    """Machine-readable action emitted by deterministic intent/policy code."""

    action: Literal["swap"] = "swap"
    chain: Literal["solana"] = "solana"
    input_mint: str
    output_mint: str
    amount: str
    mode: Literal["exact_in"] = "exact_in"
    requires_user_signature: bool = True

    @model_validator(mode="after")
    def _validate_trade(self) -> "TradeAction":
        if self.input_mint == self.output_mint:
            raise ValueError("input and output mint must differ")
        _positive_integer(self.amount)
        return self


class SwapOrderRequest(BaseModel):
    input_mint: str = Field(min_length=32, max_length=44)
    output_mint: str = Field(min_length=32, max_length=44)
    amount: str
    slippage_bps: Optional[int] = Field(default=None, ge=10, le=300)

    @field_validator("input_mint", "output_mint")
    @classmethod
    def _valid_base58_mint(cls, value: str) -> str:
        cleaned = str(value or "").strip()
        if not _BASE58_MINT_RE.match(cleaned):
            raise ValueError("mint must be a valid Solana Base58 address")
        return cleaned

    @field_validator("amount")
    @classmethod
    def _positive_atomic_amount(cls, value: str) -> str:
        return _positive_integer(value)

    @model_validator(mode="after")
    def _different_mints(self) -> "SwapOrderRequest":
        if self.input_mint == self.output_mint:
            raise ValueError("input_mint and output_mint must differ")
        return self


class SwapExecutionRequest(BaseModel):
    request_id: str = Field(min_length=8, max_length=256)
    signed_transaction: str = Field(min_length=32, max_length=100_000)


_BASE58_MINT_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def _positive_integer(value: Any) -> str:
    text = str(value or "").strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError("amount must be a positive integer in atomic units")
    return text


def _optional_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
        return float(parsed) if parsed.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _optional_int(value: Any) -> Optional[int]:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _optional_bool(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None
