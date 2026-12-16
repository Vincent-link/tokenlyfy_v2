import type { ExecutionQualityAuditResponse } from '../api/executionAudit';
import {
  buildOhlcvSparkline,
  formatBps,
  formatPct,
  formatPoolAge,
  formatUsdCompact,
  sourceModeLabel,
  verdictPresentation,
} from '../lib/executionAuditPresenter';

interface Props {
  audit: ExecutionQualityAuditResponse;
}

function authorityLabel(active?: boolean | null): string {
  if (active === false) return 'Revoked ✓';
  if (active === true) return 'Active ⚠';
  return 'Unknown';
}

export function ExecutionAuditCard({ audit }: Props) {
  const verdict = verdictPresentation(audit.verdict);
  const { metrics, token, top_pool: topPool, security } = audit;
  const sparkline = buildOhlcvSparkline(audit.ohlcv_24h, 360, 82);
  const buyPct = metrics.buy_sell_ratio_24h != null ? Math.round(metrics.buy_sell_ratio_24h * 100) : null;

  return (
    <article className={`exec-audit-card tone-${verdict.tone}`} aria-label="Pre-Trade Execution Quality Audit">
      <header className="exec-audit-header">
        <div className="exec-audit-token">
          {token.image_url ? (
            <img src={token.image_url} alt="" width={40} height={40} className="exec-audit-logo" />
          ) : (
            <span className="exec-audit-logo-fallback" aria-hidden>◉</span>
          )}
          <div>
            <div className="exec-audit-title-row">
              <h2>{token.symbol}</h2>
              <span className="exec-audit-token-name">{token.name}</span>
              <span className="exec-audit-mode-pill">{sourceModeLabel(audit.mode)}</span>
            </div>
            <code className="exec-audit-mint">{token.mint}</code>
          </div>
        </div>

        <div className="exec-audit-verdict-box">
          <span className={`exec-verdict-badge tone-${verdict.tone}`}>{verdict.badgeText}</span>
          <strong className="exec-score-value">
            {audit.score}
            <span>/100</span>
          </strong>
        </div>
      </header>

      <p className="exec-audit-headline">{verdict.headline}</p>

      {audit.blockers.length > 0 && (
        <section className="exec-callout is-blocker" role="alert">
          <strong>Hard Risk Blockers (Signing Advised Blocked)</strong>
          <ul>
            {audit.blockers.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}

      <section className="exec-metrics-grid" aria-label="Quantitative execution metrics">
        <div className="exec-metric-tile">
          <span>Order Size (Est.)</span>
          <strong>{formatUsdCompact(metrics.order_size_usd)}</strong>
          <small>{audit.amount_ui} input units</small>
        </div>
        <div className="exec-metric-tile">
          <span>CoinGecko Ref Price</span>
          <strong>{formatUsdCompact(metrics.coingecko_reference_price_usd)}</strong>
          <small>24h VWAP {formatUsdCompact(metrics.vwap_24h_usd)}</small>
        </div>
        <div className="exec-metric-tile">
          <span>Quote vs CoinGecko</span>
          <strong>{formatBps(metrics.quote_vs_coingecko_deviation_bps)}</strong>
          <small>
            {audit.jupiter_quote_summary?.checked_with_jupiter
              ? `Jupiter impact ${formatPct(metrics.jupiter_price_impact_pct)}`
              : 'Read-only CoinGecko mode'}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>Top Pool Depth</span>
          <strong>{formatUsdCompact(metrics.top_pool_reserve_usd)}</strong>
          <small>
            Order share {formatPct(metrics.order_to_top_pool_pct, 3)}
            {topPool ? ` · ${topPool.dex_id}` : ''}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>24h Realized Vol / DD</span>
          <strong>
            {formatPct(metrics.realized_vol_24h_pct)} / {formatPct(metrics.max_drawdown_24h_pct)}
          </strong>
          <small>Pool age {formatPoolAge(metrics.pool_age_hours)}</small>
        </div>
        <div className="exec-metric-tile">
          <span>Recommended Slippage</span>
          <strong>{metrics.recommended_slippage_bps} bps</strong>
          <small>{(metrics.recommended_slippage_bps / 100).toFixed(2)}% deterministic cap</small>
        </div>
      </section>

      <div className="exec-two-col">
        <section className="exec-panel">
          <h3>24h Pool OHLCV & Order Flow</h3>
          {sparkline ? (
            <div className="exec-sparkline-wrap">
              <svg viewBox="0 0 360 82" className="exec-sparkline-svg" role="img" aria-label="24h price sparkline">
                <polyline
                  fill="none"
                  stroke={sparkline.changePct != null && sparkline.changePct < 0 ? '#f08c91' : '#52d699'}
                  strokeWidth="2.2"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                  points={sparkline.points}
                />
              </svg>
              <div className="exec-sparkline-meta">
                <span>Low {formatUsdCompact(sparkline.minPrice)}</span>
                <span>High {formatUsdCompact(sparkline.maxPrice)}</span>
                {sparkline.changePct != null && (
                  <strong className={sparkline.changePct < 0 ? 'neg' : 'pos'}>
                    {sparkline.changePct > 0 ? '+' : ''}
                    {sparkline.changePct.toFixed(2)}%
                  </strong>
                )}
              </div>
            </div>
          ) : (
            <p className="exec-muted">24h OHLCV candles unavailable for this pool.</p>
          )}

          {buyPct != null && (
            <div className="exec-flow-meter">
              <div className="exec-flow-labels">
                <span>Buys {buyPct}% ({metrics.buys_24h?.toLocaleString()})</span>
                <span>Sells {100 - buyPct}% ({metrics.sells_24h?.toLocaleString()})</span>
              </div>
              <div className="exec-flow-bar">
                <div className="exec-flow-buy" style={{ width: `${buyPct}%` }} />
              </div>
              {metrics.unique_traders_24h != null && (
                <small className="exec-muted">
                  24h unique traders: {metrics.unique_traders_24h.toLocaleString()} · 24h volume {formatUsdCompact(metrics.volume_24h_usd)}
                </small>
              )}
            </div>
          )}
        </section>

        <section className="exec-panel">
          <h3>Security Telemetry & Deterministic Checks</h3>
          <dl className="exec-security-dl">
            <div>
              <dt>Mint Authority</dt>
              <dd>{authorityLabel(security?.mint_authority_active)}</dd>
            </div>
            <div>
              <dt>Freeze Authority</dt>
              <dd>{authorityLabel(security?.freeze_authority_active)}</dd>
            </div>
            <div>
              <dt>Top 10 Holders</dt>
              <dd>{formatPct(security?.top_10_holders_pct, 1)}</dd>
            </div>
            <div>
              <dt>Holders / GT Score</dt>
              <dd>
                {security?.holder_count?.toLocaleString() ?? '—'} /{' '}
                {security?.gt_score != null ? security.gt_score.toFixed(1) : '—'}
              </dd>
            </div>
          </dl>

          {audit.warnings.length > 0 && (
            <ul className="exec-list is-warn">
              {audit.warnings.map((w) => (
                <li key={w}>⚠ {w}</li>
              ))}
            </ul>
          )}
          {audit.reasons.length > 0 && (
            <ul className="exec-list is-pass">
              {audit.reasons.map((r) => (
                <li key={r}>✓ {r}</li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {audit.pools.length > 0 && (
        <section className="exec-panel exec-pools-panel">
          <h3>Top Solana Liquidity Pools (CoinGecko Onchain)</h3>
          <div className="exec-table-scroll">
            <table className="exec-pools-table">
              <thead>
                <tr>
                  <th>Pool</th>
                  <th>DEX</th>
                  <th>Reserve (USD)</th>
                  <th>24h Volume</th>
                  <th>Age</th>
                  <th>24h Buys / Sells</th>
                </tr>
              </thead>
              <tbody>
                {audit.pools.map((p) => (
                  <tr key={p.address}>
                    <td>{p.name}</td>
                    <td>{p.dex_id}</td>
                    <td>{formatUsdCompact(p.reserve_usd)}</td>
                    <td>{formatUsdCompact(p.volume_24h_usd)}</td>
                    <td>
                      {p.pool_created_at && Number.isFinite(Date.parse(audit.audited_at)) && Number.isFinite(Date.parse(p.pool_created_at))
                        ? formatPoolAge((Date.parse(audit.audited_at) - Date.parse(p.pool_created_at)) / 3_600_000)
                        : '—'}
                    </td>
                    <td>
                      {p.buys_24h ?? '—'} / {p.sells_24h ?? '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <footer className="exec-audit-footer">
        <span className="exec-attribution">{audit.attribution}</span>
        <span>Deterministic policy · Read-only (no wallet signature required)</span>
      </footer>
    </article>
  );
}
