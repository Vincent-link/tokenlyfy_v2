import type { PortfolioController } from '../../hooks/usePortfolioController';
import { shouldContinuePortfolioEnrichment } from '../../lib/portfolioEnrichment';
import { CostBasisEditor } from '../CostBasisEditor';
import { formatSignedUsd, formatUsd } from './format';

export function PortfolioOverview({ controller }: { controller: PortfolioController }) {
  const { analytics, loadActivities, pnlPresentation, positionTotalUsd, tokenTotalUsd, userId } = controller;
  return (<><section className="portfolio-pnl-overview" aria-label="投资组合概览">
    <div className="portfolio-pnl-card">
      <span>链上资产价值</span>
      <strong>{formatUsd(tokenTotalUsd + positionTotalUsd)}</strong>
    </div>
    <div className="portfolio-pnl-card">
      <span>未实现盈亏（已知成本持仓）</span>
      <strong
        className={
          analytics
            ? analytics.summary.unrealized_pnl_usd >= 0
              ? 'pnl-positive'
              : 'pnl-negative'
            : undefined
        }
      >
        {analytics ? formatSignedUsd(analytics.summary.unrealized_pnl_usd) : '同步中…'}
      </strong>
      <small>仅计算仍持有且成本可识别的部分</small>
    </div>
    <div className="portfolio-pnl-card">
      <span>已识别已实现盈亏（扣网络费前）</span>
      <strong className={pnlPresentation.realized.tone}>
        {pnlPresentation.realized.value}
      </strong>
      <small>{pnlPresentation.realized.detail}</small>
    </div>
    <div className="portfolio-pnl-card">
      <span>钱包支付网络费（已核实小计）</span>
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
      <span>Noa 辅助持仓价值</span>
      <strong>{analytics ? formatUsd(analytics.summary.noa_assisted_position_value_usd) : '同步中…'}</strong>
      <small>当前价值，不代表 Noa 已实现收益</small>
    </div>
  </section>
    {analytics && (
      <div className="portfolio-analytics-note" role="note">
        <strong>盈亏计算前提：</strong>
        当前为钱包整体口径，包含 Noa 辅助和外部操作；使用最近同步的 {analytics.history_transaction_count} 笔链上记录及加权平均成本。
        {analytics.history_complete ? '当前账本已同步至地址可见历史末端。' : '当前历史尚未同步完整，继续回填后数字可能变化。'}
        采用链上可识别成本及你补录的原始成本；未知成本部分单独列出。历史行情折算属于估算，因此不是钱包全历史盈亏或税务报告。
        网络费仅计入本钱包实际支付的部分；部分净盈亏只计算已知成本的资产与费用。
      </div>
    )}
    {analytics && <div className="portfolio-enrichment-summary">
      <div>
        {shouldContinuePortfolioEnrichment(analytics)
          ? <span role="status">正在分批补齐历史记录与费用价格，页面会自动更新。</span>
          : <span>可自动获取的数据已检查完成。</span>}
        {(analytics.enrichment?.unavailable_price_count ?? 0) > 0 && <small>部分时点暂未查到可靠行情，将稍后重试。</small>}
        <small>仍有 {analytics.tokens.filter((token) => token.cost_basis_status === 'unknown' || token.cost_basis_status === 'partial').length} 种资产存在未知成本；已补录 {analytics.enrichment?.manual_cost_count ?? 0} 笔转入。</small>
        <details>
          <summary>查看待补成本的资产</summary>
          <ul>{analytics.tokens.filter((token) => token.cost_basis_status === 'unknown' || token.cost_basis_status === 'partial').map((token) =>
            <li key={token.mint}>{token.symbol}：{token.unknown_quantity.toLocaleString('zh-CN', { maximumSignificantDigits: 9 })} 枚成本待补</li>,
          )}</ul>
        </details>
      </div>
      <CostBasisEditor key={userId} onSaved={() => loadActivities()} />
    </div>}</>);
}
