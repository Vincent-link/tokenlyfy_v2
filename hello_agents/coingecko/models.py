"""Typed Pydantic models for CoinGecko Onchain Solana data and execution audits."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


def _opt_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
        return float(parsed) if parsed.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _opt_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_authority_flag(value: Any) -> Optional[bool]:
    """Return True if authority is active/retained, False if revoked/disabled."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"yes", "true", "enabled", "active"}:
            return True
        if low in {"no", "false", "disabled", "revoked", "none"}:
            return False
    return None


class CoinGeckoTokenSnapshot(BaseModel):
    mint: str
    symbol: str
    name: str
    decimals: int = Field(default=6, ge=0, le=18)
    image_url: str = ""
    coingecko_coin_id: Optional[str] = None
    price_usd: Optional[float] = Field(default=None, ge=0)
    fdv_usd: Optional[float] = Field(default=None, ge=0)
    market_cap_usd: Optional[float] = Field(default=None, ge=0)
    total_reserve_usd: Optional[float] = Field(default=None, ge=0)
    volume_24h_usd: Optional[float] = Field(default=None, ge=0)

    @classmethod
    def from_onchain_payload(cls, raw: Dict[str, Any], *, fallback_mint: str = "") -> "CoinGeckoTokenSnapshot":
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        attrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else data
        volume_obj = attrs.get("volume_usd") if isinstance(attrs.get("volume_usd"), dict) else {}
        mint = str(attrs.get("address") or fallback_mint or "").strip()
        symbol = str(attrs.get("symbol") or "UNKNOWN").strip()
        name = str(attrs.get("name") or symbol).strip()
        decimals = _opt_int(attrs.get("decimals"))
        if decimals is None or decimals < 0 or decimals > 18:
            decimals = 6
        return cls(
            mint=mint,
            symbol=symbol,
            name=name,
            decimals=decimals,
            image_url=str(attrs.get("image_url") or ""),
            coingecko_coin_id=attrs.get("coingecko_coin_id") or None,
            price_usd=_opt_float(attrs.get("price_usd")),
            fdv_usd=_opt_float(attrs.get("fdv_usd")),
            market_cap_usd=_opt_float(attrs.get("market_cap_usd")),
            total_reserve_usd=_opt_float(attrs.get("total_reserve_in_usd")),
            volume_24h_usd=_opt_float(volume_obj.get("h24")),
        )


class CoinGeckoPoolSnapshot(BaseModel):
    address: str
    name: str
    dex_id: str = "unknown"
    reserve_usd: Optional[float] = Field(default=None, ge=0)
    pool_created_at: Optional[datetime] = None
    volume_1h_usd: Optional[float] = Field(default=None, ge=0)
    volume_24h_usd: Optional[float] = Field(default=None, ge=0)
    price_change_1h_pct: Optional[float] = None
    price_change_24h_pct: Optional[float] = None
    buys_1h: Optional[int] = Field(default=None, ge=0)
    sells_1h: Optional[int] = Field(default=None, ge=0)
    buys_24h: Optional[int] = Field(default=None, ge=0)
    sells_24h: Optional[int] = Field(default=None, ge=0)
    unique_traders_24h: Optional[int] = Field(default=None, ge=0)
    base_token_price_usd: Optional[float] = Field(default=None, ge=0)

    @classmethod
    def from_onchain_item(cls, item: Dict[str, Any]) -> "CoinGeckoPoolSnapshot":
        attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else item
        rels = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
        dex_data = (rels.get("dex") or {}).get("data") if isinstance(rels.get("dex"), dict) else {}
        vol = attrs.get("volume_usd") if isinstance(attrs.get("volume_usd"), dict) else {}
        chg = (
            attrs.get("price_change_percentage")
            if isinstance(attrs.get("price_change_percentage"), dict)
            else {}
        )
        txs = attrs.get("transactions") if isinstance(attrs.get("transactions"), dict) else {}
        tx_1h = txs.get("h1") if isinstance(txs.get("h1"), dict) else {}
        tx_24h = txs.get("h24") if isinstance(txs.get("h24"), dict) else {}
        return cls(
            address=str(attrs.get("address") or "").strip(),
            name=str(attrs.get("name") or "Pool").strip(),
            dex_id=str((dex_data or {}).get("id") or "unknown").strip(),
            reserve_usd=_opt_float(attrs.get("reserve_in_usd")),
            pool_created_at=_parse_iso_dt(attrs.get("pool_created_at")),
            volume_1h_usd=_opt_float(vol.get("h1")),
            volume_24h_usd=_opt_float(vol.get("h24")),
            price_change_1h_pct=_opt_float(chg.get("h1")),
            price_change_24h_pct=_opt_float(chg.get("h24")),
            buys_1h=_opt_int(tx_1h.get("buys")),
            sells_1h=_opt_int(tx_1h.get("sells")),
            buys_24h=_opt_int(tx_24h.get("buys")),
            sells_24h=_opt_int(tx_24h.get("sells")),
            unique_traders_24h=_opt_int(tx_24h.get("unique_traders")),
            base_token_price_usd=_opt_float(attrs.get("base_token_price_usd")),
        )


class CoinGeckoTokenSecurity(BaseModel):
    gt_score: Optional[float] = Field(default=None, ge=0, le=100)
    gt_score_details: Dict[str, float] = Field(default_factory=dict)
    holder_count: Optional[int] = Field(default=None, ge=0)
    top_10_holders_pct: Optional[float] = Field(default=None, ge=0, le=100)
    mint_authority_active: Optional[bool] = None
    freeze_authority_active: Optional[bool] = None
    is_honeypot: Optional[bool] = None
    developer_holding_pct: Optional[float] = Field(default=None, ge=0, le=100)
    coingecko_coin_id: Optional[str] = None

    @classmethod
    def from_onchain_info(cls, raw: Dict[str, Any]) -> "CoinGeckoTokenSecurity":
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        attrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else data
        holders = attrs.get("holders") if isinstance(attrs.get("holders"), dict) else {}
        dist = (
            holders.get("distribution_percentage")
            if isinstance(holders.get("distribution_percentage"), dict)
            else {}
        )
        raw_details = (
            attrs.get("gt_score_details")
            if isinstance(attrs.get("gt_score_details"), dict)
            else {}
        )
        details: Dict[str, float] = {}
        for k, v in raw_details.items():
            fv = _opt_float(v)
            if fv is not None:
                details[str(k)] = round(fv, 2)
        honeypot_raw = attrs.get("is_honeypot")
        is_honeypot = _parse_authority_flag(honeypot_raw) if honeypot_raw is not None else None
        return cls(
            gt_score=_opt_float(attrs.get("gt_score")),
            gt_score_details=details,
            holder_count=_opt_int(holders.get("count")),
            top_10_holders_pct=_opt_float(dist.get("top_10")),
            mint_authority_active=_parse_authority_flag(attrs.get("mint_authority")),
            freeze_authority_active=_parse_authority_flag(attrs.get("freeze_authority")),
            is_honeypot=is_honeypot,
            developer_holding_pct=_opt_float(attrs.get("developer_holding_percentage")),
            coingecko_coin_id=attrs.get("coingecko_coin_id") or None,
        )


class OhlcvCandle(BaseModel):
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume_usd: float = 0.0

    @classmethod
    def from_row(cls, row: List[Any]) -> Optional["OhlcvCandle"]:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            return None
        ts = _opt_int(row[0])
        o = _opt_float(row[1])
        h = _opt_float(row[2])
        lo = _opt_float(row[3])
        c = _opt_float(row[4])
        v = _opt_float(row[5]) or 0.0
        if ts is None or o is None or h is None or lo is None or c is None:
            return None
        if o <= 0 or h <= 0 or lo <= 0 or c <= 0:
            return None
        return cls(timestamp=ts, open=o, high=h, low=lo, close=c, volume_usd=max(0.0, v))


class ExecutionQualityMetrics(BaseModel):
    order_size_usd: Optional[float] = None
    coingecko_reference_price_usd: Optional[float] = None
    jupiter_effective_price_usd: Optional[float] = None
    quote_vs_coingecko_deviation_bps: Optional[float] = None
    jupiter_price_impact_pct: Optional[float] = None
    top_pool_reserve_usd: Optional[float] = None
    total_reserve_usd: Optional[float] = None
    order_to_top_pool_pct: Optional[float] = None
    pool_age_hours: Optional[float] = None
    volume_24h_usd: Optional[float] = None
    buys_24h: Optional[int] = None
    sells_24h: Optional[int] = None
    buy_sell_ratio_24h: Optional[float] = None
    unique_traders_24h: Optional[int] = None
    realized_vol_24h_pct: Optional[float] = None
    max_drawdown_24h_pct: Optional[float] = None
    vwap_24h_usd: Optional[float] = None
    recommended_slippage_bps: int = Field(default=50, ge=30, le=300)


class ExecutionQualityAudit(BaseModel):
    ok: bool = True
    mode: Literal["live_coingecko", "live_geckoterminal", "offline_replay"]
    attribution: str = "Data powered by CoinGecko API"
    input_mint: str
    output_mint: str
    amount_ui: str
    amount_atomic: str
    verdict: Literal["pass", "caution", "block"]
    score: int = Field(ge=0, le=100)
    risk_level: Literal["low", "medium", "high", "critical"]
    token: CoinGeckoTokenSnapshot
    top_pool: Optional[CoinGeckoPoolSnapshot] = None
    pools: List[CoinGeckoPoolSnapshot] = Field(default_factory=list)
    security: Optional[CoinGeckoTokenSecurity] = None
    metrics: ExecutionQualityMetrics
    jupiter_quote_summary: Optional[Dict[str, Any]] = None
    reasons: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    blockers: List[str] = Field(default_factory=list)
    ohlcv_24h: List[OhlcvCandle] = Field(default_factory=list)
    audited_at: str
