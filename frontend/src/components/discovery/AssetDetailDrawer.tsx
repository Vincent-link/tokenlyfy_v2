import { Link } from 'react-router-dom';
import type { DiscoveryCandidate } from '../../api/swap';
import { formatNumberLocale } from '../../i18n';
import { useI18n } from '../../i18n/I18nContext';
import {
  computePoolAgeDays,
  extractTokenStats24h,
  formatCompactUsd,
  formatSignedPct,
} from '../../lib/discoveryMetrics';
import { getDiscoveryQuoteAction, localizeDiscoveryRiskText } from '../../lib/discoveryQuote';
import {
  changeTone,
  DiscoveryTokenIcon,
  TOKEN_2022_PROGRAM,
  type CompareCandidateItem,
} from './DiscoveryTokenIcon';

export function AssetDetailDrawer({
  selected,
  isInCompare,
  compareDisabled,
  copiedMint,
  onClose,
  onToggleCompare,
  onCopyMint,
}: {
  selected: DiscoveryCandidate;
  isInCompare: boolean;
  compareDisabled: boolean;
  copiedMint: string | null;
  onClose: () => void;
  onToggleCompare: (token: CompareCandidateItem) => void;
  onCopyMint: (mint: string) => void;
}) {
  const { locale, pick } = useI18n();
  const numberLocale = formatNumberLocale(locale);
  const selectedQuote = getDiscoveryQuoteAction(selected.token.symbol, selected.token.mint, locale);
  const selectedStats = extractTokenStats24h(selected.token);
  const selectedAgeDays = computePoolAgeDays(selected.token, selected.risk);

  return (
    <div
      className="asset-detail-backdrop"
      role="presentation"
      onMouseDown={onClose}
    >
      <aside
        className="asset-detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="asset-detail-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="asset-detail-head">
          <div className="asset-candidate-title">
            <DiscoveryTokenIcon
              src={selected.token.logo_uri}
              symbol={selected.token.symbol}
              size={40}
              fallbackClassName="asset-token-fallback"
            />
            <div>
              <strong id="asset-detail-title">{selected.token.symbol}</strong>
              <small>{selected.token.name}</small>
            </div>
          </div>
          <button
            type="button"
            className="asset-detail-close"
            aria-label={pick('关闭资产详情', 'Close token details')}
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div className={`asset-detail-score risk-${selected.risk.level}`}>
          <span>{pick('链上技术检查', 'On-Chain Technical Check')}</span>
          <strong>{selected.risk.score}/100</strong>
          <small>
            {pick(
              '不代表市场价格风险或投资回报',
              'Does not measure price risk or expected returns',
            )}
          </small>
        </div>

        {selectedStats &&
          (selectedStats.volume24hUsd !== null ||
            selectedStats.priceChangePct !== null ||
            selectedStats.buyPressurePct !== null) && (
            <section className="asset-detail-section asset-detail-flow">
              <h3>{pick('24h 市场与买卖盘', '24h Market & Order Flow')}</h3>
              {selectedStats.buyPressurePct !== null && (
                <div className="asset-flow-block is-drawer">
                  <div className="asset-flow-labels">
                    <span className="is-buy">
                      {pick('买盘', 'Buys')}{' '}
                      {formatCompactUsd(selectedStats.buyVolumeUsd)}
                      {selectedStats.numBuys !== null
                        ? ` (${selectedStats.numBuys.toLocaleString(numberLocale)})`
                        : ''}
                    </span>
                    <span className="is-sell">
                      {pick('卖盘', 'Sells')}{' '}
                      {formatCompactUsd(selectedStats.sellVolumeUsd)}
                      {selectedStats.numSells !== null
                        ? ` (${selectedStats.numSells.toLocaleString(numberLocale)})`
                        : ''}
                    </span>
                  </div>
                  <div className="asset-flow-bar" aria-hidden="true">
                    <div
                      className="asset-flow-buy"
                      style={{ width: `${selectedStats.buyPressurePct}%` }}
                    />
                    <div
                      className="asset-flow-sell"
                      style={{ width: `${100 - selectedStats.buyPressurePct}%` }}
                    />
                  </div>
                </div>
              )}
              <dl className="asset-detail-metrics">
                <div>
                  <dt>{pick('24h 涨跌', '24h Change')}</dt>
                  <dd className={changeTone(selectedStats.priceChangePct)}>
                    {formatSignedPct(selectedStats.priceChangePct)}
                  </dd>
                </div>
                <div>
                  <dt>{pick('24h 成交量', '24h Volume')}</dt>
                  <dd>{formatCompactUsd(selectedStats.volume24hUsd)}</dd>
                </div>
                <div>
                  <dt>{pick('24h 活跃交易人数', '24h Traders')}</dt>
                  <dd>
                    {selectedStats.numTraders !== null
                      ? selectedStats.numTraders.toLocaleString(numberLocale)
                      : '—'}
                  </dd>
                </div>
                <div>
                  <dt>{pick('24h 流动性变化', '24h Liquidity Δ')}</dt>
                  <dd className={changeTone(selectedStats.liquidityChangePct)}>
                    {formatSignedPct(selectedStats.liquidityChangePct)}
                  </dd>
                </div>
              </dl>
            </section>
          )}

        <dl className="asset-detail-metrics">
          <div>
            <dt>{pick('价格', 'Price')}</dt>
            <dd>{formatCompactUsd(selected.token.price_usd)}</dd>
          </div>
          <div>
            <dt>{pick('流动性', 'Liquidity')}</dt>
            <dd>{formatCompactUsd(selected.token.liquidity_usd)}</dd>
          </div>
          <div>
            <dt>{pick('市值', 'Market Cap')}</dt>
            <dd>{formatCompactUsd(selected.token.market_cap_usd)}</dd>
          </div>
          <div>
            <dt>{pick('持有人', 'Holders')}</dt>
            <dd>{selected.token.holder_count?.toLocaleString(numberLocale) ?? '—'}</dd>
          </div>
          <div>
            <dt>{pick('自然交易分', 'Organic Score')}</dt>
            <dd>{selected.token.organic_score?.toFixed(1) ?? '—'}</dd>
          </div>
          <div>
            <dt>{pick('头部持仓', 'Top Holders')}</dt>
            <dd>
              {selected.token.top_holders_percentage == null
                ? '—'
                : `${selected.token.top_holders_percentage.toFixed(1)}%`}
            </dd>
          </div>
          <div>
            <dt>{pick('增发权限', 'Mint Authority')}</dt>
            <dd>
              {selected.token.mint_authority_disabled === true
                ? pick('已关闭', 'Revoked')
                : selected.token.mint_authority_disabled === false
                  ? pick('仍开启', 'Active')
                  : pick('未知', 'Unknown')}
            </dd>
          </div>
          <div>
            <dt>{pick('冻结权限', 'Freeze Authority')}</dt>
            <dd>
              {selected.token.freeze_authority_disabled === true
                ? pick('已关闭', 'Revoked')
                : selected.token.freeze_authority_disabled === false
                  ? pick('仍开启', 'Active')
                  : pick('未知', 'Unknown')}
            </dd>
          </div>
          <div>
            <dt>{pick('建池天数', 'Pool Age')}</dt>
            <dd>
              {selectedAgeDays !== null
                ? pick(`${selectedAgeDays} 天`, `${selectedAgeDays}d`)
                : '—'}
            </dd>
          </div>
          <div>
            <dt>{pick('代币标准', 'Program')}</dt>
            <dd>
              {selected.token.token_program === TOKEN_2022_PROGRAM
                ? 'Token-2022'
                : 'SPL Token'}
            </dd>
          </div>
        </dl>

        {selected.risk.warnings.length > 0 && (
          <section className="asset-detail-section asset-detail-warnings">
            <h3>{pick('需要注意', 'Warnings')}</h3>
            <ul>
              {selected.risk.warnings.map((warning) => (
                <li key={warning}>{localizeDiscoveryRiskText(warning, locale)}</li>
              ))}
            </ul>
          </section>
        )}
        {selected.rationale.length > 0 && (
          <section className="asset-detail-section">
            <h3>{pick('检查依据', 'Check Basis')}</h3>
            <ul>
              {selected.rationale.map((reason) => (
                <li key={reason}>{localizeDiscoveryRiskText(reason, locale)}</li>
              ))}
            </ul>
          </section>
        )}

        <div className="asset-detail-mint">
          <span>Mint</span>
          <code>{selected.token.mint}</code>
          <button type="button" onClick={() => void onCopyMint(selected.token.mint)}>
            {copiedMint === selected.token.mint ? pick('已复制', 'Copied') : pick('复制', 'Copy')}
          </button>
          <a
            className="asset-detail-mint-link"
            href={`https://solscan.io/token/${encodeURIComponent(selected.token.mint)}`}
            target="_blank"
            rel="noopener noreferrer"
          >
            Solscan ↗
          </a>
        </div>

        <div className="asset-detail-actions">
          <Link
            className="btn-primary-sm"
            to="/chat"
            state={{
              draftMessage: pick(
                `请根据链上数据分析 ${selected.token.symbol} 的技术、流动性和市场风险`,
                `Analyze ${selected.token.symbol}'s on-chain technical checks, liquidity, and market risk`,
              ),
              selected_assets: [
                { chain: 'solana', symbol: selected.token.symbol, mint: selected.token.mint },
              ],
            }}
          >
            {pick('让 Agent 深入分析', 'Deep-Dive with Assistant')}
          </Link>
          {selectedQuote && (
            <Link className="asset-detail-quote" to="/chat" state={selectedQuote}>
              {selectedQuote.label}
            </Link>
          )}
          <button
            type="button"
            className={`asset-detail-compare-btn${isInCompare ? ' is-selected' : ''}`}
            disabled={compareDisabled}
            onClick={() => onToggleCompare(selected.token)}
          >
            {isInCompare
              ? pick('✓ 已加入对比', '✓ In Compare')
              : pick('+ 加入对比', '+ Compare')}
          </button>
        </div>
        <p className="asset-detail-source">
          {pick(
            '数据来源：Jupiter Tokens V2 · 当前查询结果',
            'Source: Jupiter Tokens V2 · Live query',
          )}
        </p>
      </aside>
    </div>
  );
}
