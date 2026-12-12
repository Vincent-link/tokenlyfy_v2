"""Deterministic, explainable token risk policy.

This is deliberately separate from the LLM.  The model can explain the result,
but it cannot weaken the score, bypass a warning or make a token executable.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from .models import SolanaToken, TokenRiskAssessment


def assess_token_risk(token: SolanaToken, *, now: datetime | None = None) -> TokenRiskAssessment:
    score = 100
    reasons: List[str] = []
    warnings: List[str] = []

    if token.verified:
        reasons.append("Jupiter verified 标签")
    else:
        score -= 25
        warnings.append("未通过 Jupiter verified 标记")

    if token.mint_authority_disabled is True:
        reasons.append("增发权限已关闭")
    elif token.mint_authority_disabled is False:
        score -= 20
        warnings.append("仍保留增发权限")
    else:
        score -= 5
        warnings.append("增发权限状态未知")

    if token.freeze_authority_disabled is True:
        reasons.append("冻结权限已关闭")
    elif token.freeze_authority_disabled is False:
        score -= 20
        warnings.append("仍保留冻结权限")
    else:
        score -= 5
        warnings.append("冻结权限状态未知")

    top = token.top_holders_percentage
    if top is not None:
        if top >= 50:
            score -= 25
            warnings.append(f"头部持仓集中度很高（{top:.1f}%）")
        elif top >= 25:
            score -= 15
            warnings.append(f"头部持仓集中度偏高（{top:.1f}%）")
        else:
            reasons.append(f"头部持仓集中度较低（{top:.1f}%）")

    liquidity = token.liquidity_usd
    if liquidity is None:
        score -= 10
        warnings.append("缺少流动性数据")
    elif liquidity < 50_000:
        score -= 30
        warnings.append("流动性低于 5 万美元")
    elif liquidity < 250_000:
        score -= 15
        warnings.append("流动性低于 25 万美元")
    else:
        reasons.append("流动性达到候选资产门槛")

    holders = token.holder_count
    if holders is None:
        score -= 5
    elif holders < 100:
        score -= 20
        warnings.append("持币地址少于 100")
    elif holders < 1_000:
        score -= 10
        warnings.append("持币地址少于 1,000")
    else:
        reasons.append("持币地址数量较充足")

    organic = token.organic_score
    if organic is None:
        score -= 5
    elif organic < 30:
        score -= 20
        warnings.append("自然交易活跃度很低")
    elif organic < 60:
        score -= 10
        warnings.append("自然交易活跃度一般")
    else:
        reasons.append("自然交易活跃度较高")

    if token.first_pool_at:
        ref = now or datetime.now(timezone.utc)
        created = token.first_pool_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_days = max(0, (ref - created).days)
        if age_days < 1:
            score -= 25
            warnings.append("首个流动池创建不足 24 小时")
        elif age_days < 7:
            score -= 15
            warnings.append("首个流动池创建不足 7 天")
        else:
            reasons.append(f"已有约 {age_days} 天链上交易历史")
    else:
        age_days = None

    score = max(0, min(100, score))
    if score >= 80:
        level = "low"
    elif score >= 60:
        level = "medium"
    elif score >= 35:
        level = "high"
    else:
        level = "critical"

    eligible_for_discovery = bool(
        score >= 70
        and token.verified
        and token.mint_authority_disabled is not False
        and token.freeze_authority_disabled is not False
        and (liquidity or 0) >= 100_000
    )
    # Backward-compatible field only. Risk information is advisory and never
    # decides transaction availability; a fresh Jupiter route does.
    eligible_for_swap = True

    return TokenRiskAssessment(
        score=score,
        level=level,
        eligible_for_discovery=eligible_for_discovery,
        eligible_for_swap=eligible_for_swap,
        reasons=reasons,
        warnings=warnings,
        metrics={
            "verified": token.verified,
            "liquidity_usd": liquidity,
            "holder_count": holders,
            "organic_score": organic,
            "top_holders_percentage": top,
            "age_days": age_days,
            "advisory_only": True,
        },
    )


def assess_long_tail_execution_risk(audit: object) -> TokenRiskAssessment:
    """Convert a deterministic CoinGecko ExecutionQualityAudit into TokenRiskAssessment.

    Built for the Superteam x CoinGecko Long Tail Hackathon: exposes pre-trade
    pool-depth, quote-deviation, OHLCV volatility, and holder-security evidence
    under the same immutable TokenRiskAssessment contract used across Noa.
    """
    from hello_agents.coingecko.models import ExecutionQualityAudit

    if not isinstance(audit, ExecutionQualityAudit):
        raise TypeError("audit must be an ExecutionQualityAudit instance")

    m = audit.metrics
    sec = audit.security
    return TokenRiskAssessment(
        score=audit.score,
        level=audit.risk_level,
        eligible_for_discovery=bool(audit.verdict == "pass" and audit.score >= 75),
        eligible_for_swap=audit.verdict != "block",
        reasons=list(audit.reasons),
        warnings=list(audit.blockers) + list(audit.warnings),
        metrics={
            "verdict": audit.verdict,
            "mode": audit.mode,
            "attribution": audit.attribution,
            "order_size_usd": m.order_size_usd,
            "top_pool_reserve_usd": m.top_pool_reserve_usd,
            "order_to_top_pool_pct": m.order_to_top_pool_pct,
            "quote_vs_coingecko_deviation_bps": m.quote_vs_coingecko_deviation_bps,
            "realized_vol_24h_pct": m.realized_vol_24h_pct,
            "max_drawdown_24h_pct": m.max_drawdown_24h_pct,
            "buy_sell_ratio_24h": m.buy_sell_ratio_24h,
            "recommended_slippage_bps": m.recommended_slippage_bps,
            "holder_count": sec.holder_count if sec else None,
            "top_10_holders_pct": sec.top_10_holders_pct if sec else None,
            "gt_score": sec.gt_score if sec else None,
        },
    )
