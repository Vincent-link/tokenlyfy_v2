import type { ExecutionQualityAuditResponse } from '../api/executionAudit';
import {
  buildOhlcvSparkline,
  formatBps,
  formatPct,
  formatPoolAge,
  formatUsdCompact,
  localizeAuditFinding,
  localizeTokenDisplayName,
  sourceModeLabel,
  verdictPresentation,
} from '../lib/executionAuditPresenter';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';

interface Props {
  audit: ExecutionQualityAuditResponse;
}

export function ExecutionAuditCard({ audit }: Props) {
  const { locale, pick } = useI18n();
  const numberLocale = formatNumberLocale(locale);
  const verdict = verdictPresentation(audit.verdict, locale);
  const { metrics, token, top_pool: topPool, security } = audit;
  const sparkline = buildOhlcvSparkline(audit.ohlcv_24h, 360, 82);
  const buyPct = metrics.buy_sell_ratio_24h != null ? Math.round(metrics.buy_sell_ratio_24h * 100) : null;

  const authorityLabel = (active?: boolean | null): string => {
    if (active === false) return pick('已撤销 ✓', 'Revoked ✓');
    if (active === true) return pick('仍启用 ⚠', 'Active ⚠');
    return pick('未知', 'Unknown');
  };

  return (
    <article
      className={`exec-audit-card tone-${verdict.tone}`}
      aria-label={pick('交易前执行质量审计报告', 'Pre-Trade Execution Quality Audit')}
    >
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
              <span className="exec-audit-token-name">
                {localizeTokenDisplayName(token.name, locale)}
              </span>
              <span className="exec-audit-mode-pill">{sourceModeLabel(audit.mode, locale)}</span>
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
          <strong>
            {pick(
              '硬风控拦截项（建议阻止签名）',
              'Hard Risk Blockers (Signing Advised Blocked)',
            )}
          </strong>
          <ul>
            {audit.blockers.map((item) => (
              <li key={item}>{localizeAuditFinding(item, locale)}</li>
            ))}
          </ul>
        </section>
      )}

      <section
        className="exec-metrics-grid"
        aria-label={pick('量化执行指标', 'Quantitative execution metrics')}
      >
        <div className="exec-metric-tile">
          <span>{pick('预估下单金额', 'Order Size (Est.)')}</span>
          <strong>{formatUsdCompact(metrics.order_size_usd)}</strong>
          <small>
            {pick(`${audit.amount_ui} 单位输入资产`, `${audit.amount_ui} input units`)}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>{pick('CoinGecko 参考价', 'CoinGecko Ref Price')}</span>
          <strong>{formatUsdCompact(metrics.coingecko_reference_price_usd)}</strong>
          <small>24h VWAP {formatUsdCompact(metrics.vwap_24h_usd)}</small>
        </div>
        <div className="exec-metric-tile">
          <span>{pick('报价 vs CoinGecko 偏离', 'Quote vs CoinGecko')}</span>
          <strong>{formatBps(metrics.quote_vs_coingecko_deviation_bps)}</strong>
          <small>
            {audit.jupiter_quote_summary?.checked_with_jupiter
              ? pick(
                  `Jupiter 价格冲击 ${formatPct(metrics.jupiter_price_impact_pct)}`,
                  `Jupiter impact ${formatPct(metrics.jupiter_price_impact_pct)}`,
                )
              : pick('CoinGecko 只读模式', 'Read-only CoinGecko mode')}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>{pick('头号池流动性深度', 'Top Pool Depth')}</span>
          <strong>{formatUsdCompact(metrics.top_pool_reserve_usd)}</strong>
          <small>
            {pick(
              `下单占比 ${formatPct(metrics.order_to_top_pool_pct, 3)}`,
              `Order share ${formatPct(metrics.order_to_top_pool_pct, 3)}`,
            )}
            {topPool ? ` · ${topPool.dex_id}` : ''}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>{pick('24h 波动率 / 最大回撤', '24h Realized Vol / DD')}</span>
          <strong>
            {formatPct(metrics.realized_vol_24h_pct)} / {formatPct(metrics.max_drawdown_24h_pct)}
          </strong>
          <small>
            {pick(
              `池龄 ${formatPoolAge(metrics.pool_age_hours, locale)}`,
              `Pool age ${formatPoolAge(metrics.pool_age_hours, locale)}`,
            )}
          </small>
        </div>
        <div className="exec-metric-tile">
          <span>{pick('建议滑点上限', 'Recommended Slippage')}</span>
          <strong>{metrics.recommended_slippage_bps} bps</strong>
          <small>
            {pick(
              `${(metrics.recommended_slippage_bps / 100).toFixed(2)}% 确定性保护上限`,
              `${(metrics.recommended_slippage_bps / 100).toFixed(2)}% deterministic cap`,
            )}
          </small>
        </div>
      </section>

      <div className="exec-two-col">
        <section className="exec-panel">
          <h3>{pick('24h 池子价格走势与买卖盘流向', '24h Pool OHLCV & Order Flow')}</h3>
          {sparkline ? (
            <div className="exec-sparkline-wrap">
              <svg
                viewBox="0 0 360 82"
                className="exec-sparkline-svg"
                role="img"
                aria-label={pick('24 小时价格走势图', '24h price sparkline')}
              >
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
                <span>{pick('最低', 'Low')} {formatUsdCompact(sparkline.minPrice)}</span>
                <span>{pick('最高', 'High')} {formatUsdCompact(sparkline.maxPrice)}</span>
                {sparkline.changePct != null && (
                  <strong className={sparkline.changePct < 0 ? 'neg' : 'pos'}>
                    {sparkline.changePct > 0 ? '+' : ''}
                    {sparkline.changePct.toFixed(2)}%
                  </strong>
                )}
              </div>
            </div>
          ) : (
            <p className="exec-muted">
              {pick('该池子暂无可用的 24 小时 OHLCV K 线数据。', '24h OHLCV candles unavailable for this pool.')}
            </p>
          )}

          {buyPct != null && (
            <div className="exec-flow-meter">
              <div className="exec-flow-labels">
                <span>
                  {pick('买盘', 'Buys')} {buyPct}% ({metrics.buys_24h?.toLocaleString(numberLocale)})
                </span>
                <span>
                  {pick('卖盘', 'Sells')} {100 - buyPct}% ({metrics.sells_24h?.toLocaleString(numberLocale)})
                </span>
              </div>
              <div className="exec-flow-bar">
                <div className="exec-flow-buy" style={{ width: `${buyPct}%` }} />
              </div>
              {metrics.unique_traders_24h != null && (
                <small className="exec-muted">
                  {pick(
                    `24h 独立交易地址：${metrics.unique_traders_24h.toLocaleString(numberLocale)} · 24h 成交量 ${formatUsdCompact(metrics.volume_24h_usd)}`,
                    `24h unique traders: ${metrics.unique_traders_24h.toLocaleString(numberLocale)} · 24h volume ${formatUsdCompact(metrics.volume_24h_usd)}`,
                  )}
                </small>
              )}
            </div>
          )}
        </section>

        <section className="exec-panel">
          <h3>{pick('安全遥测与确定性检查项', 'Security Telemetry & Deterministic Checks')}</h3>
          <dl className="exec-security-dl">
            <div>
              <dt>{pick('增发权限 (Mint)', 'Mint Authority')}</dt>
              <dd>{authorityLabel(security?.mint_authority_active)}</dd>
            </div>
            <div>
              <dt>{pick('冻结权限 (Freeze)', 'Freeze Authority')}</dt>
              <dd>{authorityLabel(security?.freeze_authority_active)}</dd>
            </div>
            <div>
              <dt>{pick('前 10 持仓占比', 'Top 10 Holders')}</dt>
              <dd>{formatPct(security?.top_10_holders_pct, 1)}</dd>
            </div>
            <div>
              <dt>{pick('持币地址数 / GT 评分', 'Holders / GT Score')}</dt>
              <dd>
                {security?.holder_count?.toLocaleString(numberLocale) ?? '—'} /{' '}
                {security?.gt_score != null ? security.gt_score.toFixed(1) : '—'}
              </dd>
            </div>
          </dl>

          {audit.warnings.length > 0 && (
            <ul className="exec-list is-warn">
              {audit.warnings.map((w) => (
                <li key={w}>⚠ {localizeAuditFinding(w, locale)}</li>
              ))}
            </ul>
          )}
          {audit.reasons.length > 0 && (
            <ul className="exec-list is-pass">
              {audit.reasons.map((r) => (
                <li key={r}>✓ {localizeAuditFinding(r, locale)}</li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {audit.pools.length > 0 && (
        <section className="exec-panel exec-pools-panel">
          <h3>
            {pick(
              'Solana 头号流动性池（CoinGecko Onchain）',
              'Top Solana Liquidity Pools (CoinGecko Onchain)',
            )}
          </h3>
          <div className="exec-table-scroll">
            <table className="exec-pools-table">
              <thead>
                <tr>
                  <th>{pick('交易池', 'Pool')}</th>
                  <th>DEX</th>
                  <th>{pick('池深 (USD)', 'Reserve (USD)')}</th>
                  <th>{pick('24h 成交量', '24h Volume')}</th>
                  <th>{pick('池龄', 'Age')}</th>
                  <th>{pick('24h 买 / 卖笔数', '24h Buys / Sells')}</th>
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
                      {p.pool_created_at &&
                      Number.isFinite(Date.parse(audit.audited_at)) &&
                      Number.isFinite(Date.parse(p.pool_created_at))
                        ? formatPoolAge(
                            (Date.parse(audit.audited_at) - Date.parse(p.pool_created_at)) / 3_600_000,
                            locale,
                          )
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
        <span className="exec-attribution">
          {pick('数据由 CoinGecko API 提供支持 · Data powered by CoinGecko API', audit.attribution)}
        </span>
        <span>
          {pick(
            '确定性风控规则 · 纯只读模式（无需钱包签名）',
            'Deterministic policy · Read-only (no wallet signature required)',
          )}
        </span>
      </footer>
    </article>
  );
}
