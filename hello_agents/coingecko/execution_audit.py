"""Deterministic pre-trade execution quality and long-tail risk auditor.

All metrics, slippage recommendations, score penalties, and pass/caution/block
verdicts are computed strictly in deterministic Python—never delegated to an LLM.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from .models import (
    CoinGeckoPoolSnapshot,
    CoinGeckoTokenSecurity,
    CoinGeckoTokenSnapshot,
    ExecutionQualityAudit,
    ExecutionQualityMetrics,
    OhlcvCandle,
)

ATTRIBUTION_TEXT = "Data powered by CoinGecko API"
SOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
JUP_MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"

HACKATHON_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "deep_major_sol_usdc",
        "label": "Deep Major Pool: 1 SOL → USDC",
        "description": "High-liquidity benchmark pair verifying low deviation, deep reserves, and pass gate.",
        "input_mint": SOL_MINT,
        "output_mint": USDC_MINT,
        "amount": "1",
        "scenario": None,
        "expected_verdict": "pass",
    },
    {
        "id": "longtail_bonk_live",
        "label": "Live Long-Tail Audit: 2 SOL → BONK",
        "description": "Real-time CoinGecko Solana DEX pools, 24h OHLCV volatility, buy/sell flow & holder concentration.",
        "input_mint": SOL_MINT,
        "output_mint": BONK_MINT,
        "amount": "2",
        "scenario": None,
        "expected_verdict": "live",
    },
    {
        "id": "large_order_stress_jup",
        "label": "Size-Impact Stress: 250 SOL → JUP",
        "description": "Large order stress-testing order-to-pool depth ratio and volatility-adjusted slippage.",
        "input_mint": SOL_MINT,
        "output_mint": JUP_MINT,
        "amount": "250",
        "scenario": None,
        "expected_verdict": "live",
    },
    {
        "id": "thin_pool_trap_replay",
        "label": "Thin-Pool Rug Trap (Deterministic BLOCK)",
        "description": "Reproducible offline replay: 4h-old $9.2k pool, 88% sell flow, active mint authority, +612 bps adverse quote.",
        "input_mint": SOL_MINT,
        "output_mint": "7TrapThinPoo11111111111111111111111111111111",
        "amount": "15",
        "scenario": "thin_pool_trap",
        "expected_verdict": "block",
    },
]


def compute_ohlcv_stats(
    candles: Sequence[OhlcvCandle],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (realized_vol_24h_pct, max_drawdown_24h_pct, vwap_24h_usd)."""
    ordered = sorted(candles, key=lambda c: c.timestamp)
    if not ordered:
        return None, None, None

    # Volume-weighted average price using typical price (H+L+C)/3.
    weighted_sum = 0.0
    total_vol = 0.0
    for c in ordered:
        typical = (c.high + c.low + c.close) / 3.0
        if c.volume_usd > 0:
            weighted_sum += typical * c.volume_usd
            total_vol += c.volume_usd
    vwap = (
        weighted_sum / total_vol
        if total_vol > 0
        else sum(c.close for c in ordered) / len(ordered)
    )

    # Peak-to-trough max drawdown across candle highs/lows.
    peak = ordered[0].high
    max_dd = 0.0
    for c in ordered:
        if c.high > peak:
            peak = c.high
        if peak > 0:
            dd = (peak - c.low) / peak * 100.0
            if dd > max_dd:
                max_dd = dd

    # 24h realized volatility from hourly log returns (scaled by sqrt(24)).
    log_returns: List[float] = []
    for prev, curr in zip(ordered, ordered[1:]):
        if prev.close > 0 and curr.close > 0:
            log_returns.append(math.log(curr.close / prev.close))

    realized_vol_24h: Optional[float] = None
    if len(log_returns) >= 2:
        mean_r = sum(log_returns) / len(log_returns)
        var = sum((r - mean_r) ** 2 for r in log_returns) / (len(log_returns) - 1)
        realized_vol_24h = math.sqrt(max(0.0, var)) * math.sqrt(24.0) * 100.0

    return (
        round(realized_vol_24h, 2) if realized_vol_24h is not None else None,
        round(max_dd, 2),
        vwap,
    )


def _extract_jupiter_metrics(
    jupiter_quote: Optional[Dict[str, Any]],
    *,
    order_size_usd: Optional[float],
    output_decimals: int,
) -> Tuple[Optional[float], Optional[float], Optional[Dict[str, Any]]]:
    if not isinstance(jupiter_quote, dict) or not jupiter_quote:
        return None, None, None

    out_amount_raw = jupiter_quote.get("outAmount") or jupiter_quote.get("out_amount")
    effective_price_usd: Optional[float] = None
    out_ui: Optional[float] = None
    if out_amount_raw is not None:
        try:
            out_ui = float(Decimal(str(out_amount_raw)) / (Decimal(10) ** output_decimals))
            if out_ui > 0 and order_size_usd and order_size_usd > 0:
                effective_price_usd = order_size_usd / out_ui
        except (InvalidOperation, ValueError, ZeroDivisionError):
            out_ui = None

    price_impact_pct: Optional[float] = None
    raw_impact = jupiter_quote.get("priceImpactPct")
    if raw_impact is None:
        raw_impact = jupiter_quote.get("price_impact_pct")
    if raw_impact is not None:
        try:
            price_impact_pct = abs(float(Decimal(str(raw_impact))))
            # Some Jupiter responses express 0.004 as 0.4%; keep percentage values
            # as provided if already in percent form, else document transparently.
        except (InvalidOperation, ValueError):
            price_impact_pct = None

    route_labels: List[str] = []
    route_plan = jupiter_quote.get("routePlan")
    if isinstance(route_plan, list):
        for step in route_plan:
            if not isinstance(step, dict):
                continue
            swap_info = step.get("swapInfo")
            if isinstance(swap_info, dict) and swap_info.get("label"):
                route_labels.append(str(swap_info["label"]))

    summary = {
        "checked_with_jupiter": True,
        "router": str(jupiter_quote.get("router") or "jupiter"),
        "swap_mode": str(jupiter_quote.get("swapMode") or "ExactIn"),
        "out_amount_atomic": str(out_amount_raw) if out_amount_raw is not None else None,
        "out_amount_ui": round(out_ui, 6) if out_ui is not None else None,
        "price_impact_pct": round(price_impact_pct, 4) if price_impact_pct is not None else None,
        "route_labels": route_labels,
    }
    return effective_price_usd, price_impact_pct, summary


def _compute_recommended_slippage_bps(
    *,
    realized_vol_24h_pct: Optional[float],
    order_to_top_pool_pct: Optional[float],
    jupiter_price_impact_pct: Optional[float],
) -> int:
    # Base 30 bps + fraction of hourly volatility + estimated pool depth impact.
    bps = 30.0
    if realized_vol_24h_pct is not None:
        hourly_vol_bps = (realized_vol_24h_pct / math.sqrt(24.0)) * 100.0
        bps += min(140.0, hourly_vol_bps * 0.6)
    if order_to_top_pool_pct is not None:
        bps += min(120.0, order_to_top_pool_pct * 35.0)
    if jupiter_price_impact_pct is not None:
        bps = max(bps, jupiter_price_impact_pct * 100.0 + 35.0)
    return int(max(30, min(300, round(bps / 5.0) * 5)))


def audit_execution_quality(
    *,
    input_mint: str,
    output_mint: str,
    amount_ui: str,
    amount_atomic: str,
    input_price_usd: Optional[float],
    token: CoinGeckoTokenSnapshot,
    pools: Sequence[CoinGeckoPoolSnapshot],
    security: Optional[CoinGeckoTokenSecurity],
    ohlcv_24h: Sequence[OhlcvCandle],
    jupiter_quote: Optional[Dict[str, Any]] = None,
    source_mode: Literal["live_coingecko", "live_geckoterminal", "offline_replay"] = "live_geckoterminal",
    now: Optional[datetime] = None,
) -> ExecutionQualityAudit:
    """Compute a deterministic pre-trade execution quality and long-tail risk audit."""
    ref_now = now or datetime.now(timezone.utc)
    sorted_pools = sorted(pools, key=lambda p: p.reserve_usd or 0.0, reverse=True)
    top_pool = sorted_pools[0] if sorted_pools else None

    try:
        amount_dec = Decimal(str(amount_ui))
        order_size_usd = (
            float(amount_dec * Decimal(str(input_price_usd)))
            if input_price_usd is not None and input_price_usd > 0 and amount_dec > 0
            else None
        )
    except (InvalidOperation, ValueError):
        order_size_usd = None

    realized_vol_24h, max_dd_24h, vwap_24h = compute_ohlcv_stats(ohlcv_24h)
    ref_price_usd = token.price_usd or (top_pool.base_token_price_usd if top_pool else None) or vwap_24h

    jup_effective_price, jup_price_impact_pct, jup_summary = _extract_jupiter_metrics(
        jupiter_quote,
        order_size_usd=order_size_usd,
        output_decimals=token.decimals,
    )

    deviation_bps: Optional[float] = None
    if jup_effective_price is not None and ref_price_usd is not None and ref_price_usd > 0:
        # Positive bps means paying MORE per token than CoinGecko reference price (adverse).
        deviation_bps = round(((jup_effective_price - ref_price_usd) / ref_price_usd) * 10_000.0, 1)

    top_reserve = top_pool.reserve_usd if top_pool else None
    total_reserve = token.total_reserve_usd or (
        sum(p.reserve_usd or 0.0 for p in sorted_pools) if sorted_pools else None
    )
    order_to_pool_pct: Optional[float] = None
    if order_size_usd is not None and top_reserve is not None and top_reserve > 0:
        order_to_pool_pct = round((order_size_usd / top_reserve) * 100.0, 3)

    pool_age_hours: Optional[float] = None
    if top_pool and top_pool.pool_created_at:
        created = top_pool.pool_created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        pool_age_hours = round(max(0.0, (ref_now - created).total_seconds() / 3600.0), 1)

    buys_24h = top_pool.buys_24h if top_pool else None
    sells_24h = top_pool.sells_24h if top_pool else None
    buy_sell_ratio_24h: Optional[float] = None
    if buys_24h is not None and sells_24h is not None and (buys_24h + sells_24h) > 0:
        buy_sell_ratio_24h = round(buys_24h / (buys_24h + sells_24h), 3)

    recommended_slippage_bps = _compute_recommended_slippage_bps(
        realized_vol_24h_pct=realized_vol_24h,
        order_to_top_pool_pct=order_to_pool_pct,
        jupiter_price_impact_pct=jup_price_impact_pct,
    )

    score = 100
    reasons: List[str] = []
    warnings: List[str] = []
    blockers: List[str] = []

    # 1. Pool liquidity depth & order-size impact
    if top_reserve is None:
        score -= 15
        warnings.append("Missing CoinGecko top-pool liquidity depth data.")
    elif top_reserve < 15_000:
        score -= 35
        blockers.append(
            f"Ultra-thin top pool reserve (${top_reserve:,.0f} < $15,000 threshold): severe slippage and rug risk."
        )
    elif top_reserve < 100_000:
        score -= 18
        warnings.append(
            f"Shallow top DEX pool (${top_reserve:,.0f} < $100,000); split large orders."
        )
    else:
        reasons.append(f"Deep primary DEX pool liquidity (${top_reserve:,.0f} on {top_pool.dex_id if top_pool else 'Solana'}).")

    if order_to_pool_pct is not None:
        if order_to_pool_pct >= 5.0:
            score -= 30
            blockers.append(
                f"Order size (${order_size_usd:,.0f}) is {order_to_pool_pct:.2f}% of top pool depth (>= 5% hard cap)."
            )
        elif order_to_pool_pct >= 1.5:
            score -= 15
            warnings.append(
                f"Order consumes {order_to_pool_pct:.2f}% of top pool reserve; elevated price impact likely."
            )
        else:
            reasons.append(f"Order size is well within top pool depth ({order_to_pool_pct:.3f}%).")

    # 2. Cross-source quote deviation (Jupiter vs CoinGecko reference)
    if deviation_bps is not None:
        if deviation_bps >= 400.0:
            score -= 35
            blockers.append(
                f"Adverse execution deviation: Jupiter quote is +{deviation_bps:.1f} bps worse than CoinGecko reference (>= 400 bps limit)."
            )
        elif deviation_bps >= 150.0:
            score -= 15
            warnings.append(
                f"Jupiter execution price is +{deviation_bps:.1f} bps above CoinGecko reference price."
            )
        elif deviation_bps <= -350.0:
            score -= 10
            warnings.append(
                f"Large negative spread ({deviation_bps:.1f} bps vs CoinGecko); verify pool price freshness before signing."
            )
        else:
            reasons.append(
                f"Jupiter quote aligns closely with CoinGecko reference ({deviation_bps:+.1f} bps)."
            )

    if jup_price_impact_pct is not None:
        if jup_price_impact_pct >= 5.0:
            score -= 25
            blockers.append(
                f"Jupiter reported price impact {jup_price_impact_pct:.2f}% exceeds 5.0% safety ceiling."
            )
        elif jup_price_impact_pct >= 1.0:
            score -= 10
            warnings.append(f"Elevated Jupiter price impact ({jup_price_impact_pct:.2f}%).")

    # 3. Pool maturity & 24h order-flow balance
    if pool_age_hours is not None:
        if pool_age_hours < 24.0:
            score -= 20
            warnings.append(f"Primary pool is brand new ({pool_age_hours:.1f}h old < 24h).")
        elif pool_age_hours < 168.0:
            score -= 8
            warnings.append(f"Primary pool has limited history ({pool_age_hours / 24.0:.1f} days old).")
        else:
            reasons.append(f"Established primary pool ({pool_age_hours / 24.0:.0f} days on-chain history).")

    total_txs_24h = (buys_24h or 0) + (sells_24h or 0)
    if buy_sell_ratio_24h is not None and total_txs_24h >= 20:
        if buy_sell_ratio_24h < 0.25:
            score -= 18
            warnings.append(
                f"Heavy 24h sell pressure ({buy_sell_ratio_24h * 100:.1f}% buys across {total_txs_24h} trades)."
            )
        elif buy_sell_ratio_24h > 0.85:
            score -= 12
            warnings.append(
                f"Extreme one-sided buy skew ({buy_sell_ratio_24h * 100:.1f}% buys); monitor for pump/exit risk."
            )
        else:
            reasons.append(
                f"Balanced 24h order flow ({buy_sell_ratio_24h * 100:.1f}% buys / {(1 - buy_sell_ratio_24h) * 100:.1f}% sells)."
            )

    # 4. 24h OHLCV realized volatility & drawdown
    if realized_vol_24h is not None:
        if realized_vol_24h >= 25.0:
            score -= 15
            warnings.append(f"Extreme 24h realized volatility ({realized_vol_24h:.1f}%).")
        elif realized_vol_24h >= 12.0:
            score -= 8
            warnings.append(f"Elevated 24h realized volatility ({realized_vol_24h:.1f}%).")
        else:
            reasons.append(f"Contained 24h realized volatility ({realized_vol_24h:.2f}%).")

    if max_dd_24h is not None and max_dd_24h >= 15.0:
        score -= 10
        warnings.append(f"Steep 24h intraday drawdown ({max_dd_24h:.1f}%).")

    # 5. CoinGecko Token Security & Holder Distribution
    if security is not None:
        if security.is_honeypot is True:
            score -= 50
            blockers.append("CoinGecko security telemetry flagged token as a potential honeypot.")
        if security.mint_authority_active is True:
            score -= 20
            warnings.append("Mint authority is still active (supply can be inflated).")
        elif security.mint_authority_active is False:
            reasons.append("Mint authority revoked.")
        if security.freeze_authority_active is True:
            score -= 20
            warnings.append("Freeze authority is still active (accounts can be frozen).")
        elif security.freeze_authority_active is False:
            reasons.append("Freeze authority revoked.")
        if security.top_10_holders_pct is not None:
            if security.top_10_holders_pct >= 60.0:
                score -= 20
                warnings.append(f"High top-10 holder concentration ({security.top_10_holders_pct:.1f}%).")
            elif security.top_10_holders_pct >= 35.0:
                score -= 8
                warnings.append(f"Moderate top-10 holder concentration ({security.top_10_holders_pct:.1f}%).")
            else:
                reasons.append(f"Distributed holder base (top 10 hold {security.top_10_holders_pct:.1f}%).")
        if security.developer_holding_pct is not None and security.developer_holding_pct >= 10.0:
            score -= 15
            warnings.append(f"Developer wallet holds {security.developer_holding_pct:.1f}% of supply.")

    score = max(0, min(100, score))
    if blockers or score < 35:
        verdict: Literal["pass", "caution", "block"] = "block"
    elif score < 75 or len(warnings) >= 2:
        verdict = "caution"
    else:
        verdict = "pass"

    if score >= 80 and not blockers:
        risk_level: Literal["low", "medium", "high", "critical"] = "low"
    elif score >= 60 and not blockers:
        risk_level = "medium"
    elif score >= 35 and not blockers:
        risk_level = "high"
    else:
        risk_level = "critical"

    metrics = ExecutionQualityMetrics(
        order_size_usd=round(order_size_usd, 2) if order_size_usd is not None else None,
        coingecko_reference_price_usd=ref_price_usd,
        jupiter_effective_price_usd=jup_effective_price,
        quote_vs_coingecko_deviation_bps=deviation_bps,
        jupiter_price_impact_pct=jup_price_impact_pct,
        top_pool_reserve_usd=round(top_reserve, 2) if top_reserve is not None else None,
        total_reserve_usd=round(total_reserve, 2) if total_reserve is not None else None,
        order_to_top_pool_pct=order_to_pool_pct,
        pool_age_hours=pool_age_hours,
        volume_24h_usd=round(token.volume_24h_usd, 2) if token.volume_24h_usd is not None else None,
        buys_24h=buys_24h,
        sells_24h=sells_24h,
        buy_sell_ratio_24h=buy_sell_ratio_24h,
        unique_traders_24h=top_pool.unique_traders_24h if top_pool else None,
        realized_vol_24h_pct=realized_vol_24h,
        max_drawdown_24h_pct=max_dd_24h,
        vwap_24h_usd=vwap_24h,
        recommended_slippage_bps=recommended_slippage_bps,
    )

    return ExecutionQualityAudit(
        ok=True,
        mode=source_mode,
        attribution=ATTRIBUTION_TEXT,
        input_mint=input_mint,
        output_mint=output_mint,
        amount_ui=str(amount_ui),
        amount_atomic=str(amount_atomic),
        verdict=verdict,
        score=score,
        risk_level=risk_level,
        token=token,
        top_pool=top_pool,
        pools=list(sorted_pools[:5]),
        security=security,
        metrics=metrics,
        jupiter_quote_summary=jup_summary,
        reasons=reasons,
        warnings=warnings,
        blockers=blockers,
        ohlcv_24h=list(sorted(ohlcv_24h, key=lambda c: c.timestamp)),
        audited_at=ref_now.isoformat(),
    )


def build_thin_pool_trap_replay(*, amount_ui: str = "15", now: Optional[datetime] = None) -> ExecutionQualityAudit:
    """Deterministic thin-pool stress fixture demonstrating hard BLOCK protection."""
    ref_now = now or datetime.now(timezone.utc)
    trap_mint = "7TrapThinPoo11111111111111111111111111111111"
    token = CoinGeckoTokenSnapshot(
        mint=trap_mint,
        symbol="THINTRAP",
        name="Thin-Pool Long-Tail Demo Token",
        decimals=6,
        price_usd=0.0042,
        fdv_usd=420_000.0,
        total_reserve_usd=9_200.0,
        volume_24h_usd=18_500.0,
    )
    pool = CoinGeckoPoolSnapshot(
        address="9ThinPoolAddr1111111111111111111111111111111",
        name="THINTRAP / SOL",
        dex_id="raydium",
        reserve_usd=9_200.0,
        pool_created_at=ref_now - timedelta(hours=4.2),
        volume_1h_usd=4_100.0,
        volume_24h_usd=18_500.0,
        price_change_1h_pct=-19.4,
        price_change_24h_pct=-42.0,
        buys_1h=11,
        sells_1h=94,
        buys_24h=32,
        sells_24h=238,
        unique_traders_24h=47,
        base_token_price_usd=0.0042,
    )
    security = CoinGeckoTokenSecurity(
        gt_score=18.5,
        gt_score_details={"pool": 14.0, "transaction": 21.0, "creation": 10.0, "holders": 15.0},
        holder_count=68,
        top_10_holders_pct=74.8,
        mint_authority_active=True,
        freeze_authority_active=True,
        is_honeypot=False,
        developer_holding_pct=18.5,
    )
    # Simulated 24h choppy dump candles (28% drawdown, high volatility)
    base_ts = int((ref_now - timedelta(hours=12)).timestamp())
    prices = [0.0068, 0.0071, 0.0064, 0.0059, 0.0062, 0.0053, 0.0048, 0.0051, 0.0044, 0.0040, 0.0045, 0.0042]
    candles = [
        OhlcvCandle(
            timestamp=base_ts + i * 3600,
            open=p * 1.03,
            high=p * 1.09,
            low=p * 0.91,
            close=p,
            volume_usd=1_500.0,
        )
        for i, p in enumerate(prices)
    ]
    # 15 SOL @ $160 = $2,400 order -> 26.1% of $9.2k pool; simulated Jupiter quote +612 bps worse
    sol_price = 160.0
    try:
        amt_dec = Decimal(str(amount_ui))
        amt_atomic = str(int(amt_dec * Decimal(10**9)))
        order_usd = float(amt_dec) * sol_price
    except (InvalidOperation, ValueError):
        amt_atomic = str(15 * 10**9)
        order_usd = 2400.0
    adverse_price = 0.0042 * 1.0612
    out_atomic = str(int((order_usd / adverse_price) * (10**6)))
    fake_jup_quote = {
        "router": "metis",
        "swapMode": "ExactIn",
        "outAmount": out_atomic,
        "priceImpactPct": "6.12",
        "routePlan": [{"swapInfo": {"label": "Raydium"}}],
    }
    return audit_execution_quality(
        input_mint=SOL_MINT,
        output_mint=trap_mint,
        amount_ui=amount_ui,
        amount_atomic=amt_atomic,
        input_price_usd=sol_price,
        token=token,
        pools=[pool],
        security=security,
        ohlcv_24h=candles,
        jupiter_quote=fake_jup_quote,
        source_mode="offline_replay",
        now=ref_now,
    )
