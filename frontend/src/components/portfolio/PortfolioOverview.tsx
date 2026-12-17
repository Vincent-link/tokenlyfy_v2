import type { PortfolioController } from '../../hooks/usePortfolioController';
import { formatNumberLocale } from '../../i18n';
import { useI18n } from '../../i18n/I18nContext';
import { shouldContinuePortfolioEnrichment } from '../../lib/portfolioEnrichment';
import { buildPortfolioPnlPresentation } from '../../lib/portfolioPnl';
import { CostBasisEditor } from '../CostBasisEditor';
import { formatSignedUsd, formatUsd } from './format';

export function PortfolioOverview({ controller }: { controller: PortfolioController }) {
  const { locale, pick } = useI18n();
  const numLocale = formatNumberLocale(locale);
  const { analytics, loadActivities, positionTotalUsd, tokenTotalUsd, userId } = controller;
  const pnlPresentation = buildPortfolioPnlPresentation(analytics, locale);
  const unknownCostTokens = analytics
    ? analytics.tokens.filter((token) => token.cost_basis_status === 'unknown' || token.cost_basis_status === 'partial')
    : [];

  return (
    <>
      <section className="portfolio-pnl-overview" aria-label={pick('投资组合概览', 'Portfolio overview')}>
        <div className="portfolio-pnl-card">
          <span>{pick('链上资产价值', 'On-Chain Portfolio Value')}</span>
          <strong>{formatUsd(tokenTotalUsd + positionTotalUsd)}</strong>
        </div>
        <div className="portfolio-pnl-card">
          <span>{pick('未实现盈亏（已知成本持仓）', 'Unrealized PnL (Known Basis)')}</span>
          <strong
            className={
              analytics
                ? analytics.summary.unrealized_pnl_usd >= 0
                  ? 'pnl-positive'
                  : 'pnl-negative'
                : undefined
            }
          >
            {analytics ? formatSignedUsd(analytics.summary.unrealized_pnl_usd) : pick('同步中…', 'Syncing…')}
          </strong>
          <small>{pick('仅计算仍持有且成本可识别的部分', 'Only held balances with identifiable cost basis')}</small>
        </div>
        <div className="portfolio-pnl-card">
          <span>{pick('已识别已实现盈亏（扣网络费前）', 'Realized PnL (Before Fees)')}</span>
          <strong className={pnlPresentation.realized.tone}>
            {pnlPresentation.realized.value}
          </strong>
          <small>{pnlPresentation.realized.detail}</small>
        </div>
        <div className="portfolio-pnl-card">
          <span>{pick('钱包支付网络费（已核实小计）', 'Wallet Network Fees (Verified)')}</span>
          <strong>{pnlPresentation.fees.value}</strong>
          <small>{pnlPresentation.fees.usd}</small>
          <small>{pnlPresentation.fees.detail}</small>
        </div>
        <div className="portfolio-pnl-card">
          <span>{pnlPresentation.netLabel}</span>
          <strong className={pnlPresentation.net.tone}>{pnlPresentation.net.value}</strong>
          <small>{pnlPresentation.net.detail}</small>
        </div>
        <div className="portfolio-pnl-card portfolio-pnl-card-noa">
          <span>{pick('Noa 辅助持仓价值', 'Noa-Assisted Holdings Value')}</span>
          <strong>
            {analytics
              ? formatUsd(analytics.summary.noa_assisted_position_value_usd)
              : pick('同步中…', 'Syncing…')}
          </strong>
          <small>{pick('当前价值，不代表 Noa 已实现收益', 'Current market value, not realized return')}</small>
        </div>
      </section>
      {analytics && (
        <div className="portfolio-analytics-note" role="note">
          <strong>{pick('盈亏计算前提：', 'PnL Methodology: ')}</strong>
          {pick(
            <>
              当前为钱包整体口径，包含 Noa 辅助和外部操作；使用最近同步的 {analytics.history_transaction_count} 笔链上记录及加权平均成本。
              {analytics.history_complete ? '当前账本已同步至地址可见历史末端。' : '当前历史尚未同步完整，继续回填后数字可能变化。'}
              采用链上可识别成本及你补录的原始成本；未知成本部分单独列出。历史行情折算属于估算，因此不是钱包全历史盈亏或税务报告。
              网络费仅计入本钱包实际支付的部分；部分净盈亏只计算已知成本的资产与费用。
            </>,
            <>
              Wallet-wide view covering both Noa-assisted and external activity, computed with weighted-average cost across {analytics.history_transaction_count} synced on-chain transactions.{' '}
              {analytics.history_complete
                ? 'Synced through the end of visible address history.'
                : 'History sync is incomplete; numbers may update as older records backfill.'}{' '}
              Uses identifiable on-chain basis plus manual cost entries; unknown basis is tracked separately. Historical USD conversions are estimates and not tax advice.
            </>,
          )}
        </div>
      )}
      {analytics && (
        <div className="portfolio-enrichment-summary">
          <div>
            {shouldContinuePortfolioEnrichment(analytics) ? (
              <span role="status">
                {pick(
                  '正在分批补齐历史记录与费用价格，页面会自动更新。',
                  'Enriching historical transactions and fee prices in batches — updates automatically.',
                )}
              </span>
            ) : (
              <span>{pick('可自动获取的数据已检查完成。', 'Automatic history enrichment complete.')}</span>
            )}
            {(analytics.enrichment?.unavailable_price_count ?? 0) > 0 && (
              <small>
                {pick(
                  '部分时点暂未查到可靠行情，将稍后重试。',
                  'Reliable historical prices were unavailable for some timestamps and will retry later.',
                )}
              </small>
            )}
            <small>
              {pick(
                `仍有 ${unknownCostTokens.length} 种资产存在未知成本；已补录 ${analytics.enrichment?.manual_cost_count ?? 0} 笔转入。`,
                `${unknownCostTokens.length} asset(s) still have unknown cost basis; ${analytics.enrichment?.manual_cost_count ?? 0} transfer(s) manually recorded.`,
              )}
            </small>
            <details>
              <summary>{pick('查看待补成本的资产', 'View assets missing cost basis')}</summary>
              <ul>
                {unknownCostTokens.map((token) => (
                  <li key={token.mint}>
                    {pick(
                      `${token.symbol}：${token.unknown_quantity.toLocaleString(numLocale, { maximumSignificantDigits: 9 })} 枚成本待补`,
                      `${token.symbol}: ${token.unknown_quantity.toLocaleString(numLocale, { maximumSignificantDigits: 9 })} units missing cost basis`,
                    )}
                  </li>
                ))}
              </ul>
            </details>
          </div>
          <CostBasisEditor key={userId} onSaved={() => loadActivities()} />
        </div>
      )}
    </>
  );
}
