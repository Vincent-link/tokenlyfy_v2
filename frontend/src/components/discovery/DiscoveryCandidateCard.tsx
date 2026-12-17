import { Link } from 'react-router-dom';
import type { DiscoveryCandidate } from '../../api/swap';
import { useI18n } from '../../i18n/I18nContext';
import {
  extractTokenStats24h,
  formatCompactUsd,
  formatSignedPct,
  getDisplayTags,
} from '../../lib/discoveryMetrics';
import { getDiscoveryQuoteAction, localizeDiscoveryRiskText } from '../../lib/discoveryQuote';
import {
  changeTone,
  DiscoveryTokenIcon,
  type CompareCandidateItem,
} from './DiscoveryTokenIcon';

export function DiscoveryCandidateCard({
  candidate,
  isInCompare,
  compareDisabled,
  copiedMint,
  onSelect,
  onToggleCompare,
  onCopyMint,
}: {
  candidate: DiscoveryCandidate;
  isInCompare: boolean;
  compareDisabled: boolean;
  copiedMint: string | null;
  onSelect: (candidate: DiscoveryCandidate) => void;
  onToggleCompare: (token: CompareCandidateItem) => void;
  onCopyMint: (mint: string) => void;
}) {
  const { locale, pick } = useI18n();
  const { token, risk, rationale } = candidate;
  const stats = extractTokenStats24h(token);
  const tags = getDisplayTags(token);
  const quoteAction = getDiscoveryQuoteAction(token.symbol, token.mint, locale);
  const primaryWarning = risk.warnings[0] ?? null;
  const cardSignals: { text: string; isWarning: boolean }[] = [];
  if (primaryWarning) {
    cardSignals.push({ text: primaryWarning, isWarning: true });
  }
  for (const item of rationale) {
    if (cardSignals.length >= 2) break;
    if (item.startsWith('24h 交易量约')) continue;
    if (item !== primaryWarning) {
      cardSignals.push({ text: item, isWarning: false });
    }
  }

  return (
    <article className="asset-candidate-card">
      <div className="asset-candidate-head">
        <div className="asset-candidate-title">
          <DiscoveryTokenIcon
            src={token.logo_uri}
            symbol={token.symbol}
            size={36}
            fallbackClassName="asset-token-fallback"
          />
          <div className="asset-candidate-identity">
            <div className="asset-symbol-row">
              <strong>{token.symbol}</strong>
              {tags.map((tag) => (
                <span key={tag.id} className={`asset-tag-chip tone-${tag.tone}`}>
                  {pick(tag.labelZh, tag.labelEn)}
                </span>
              ))}
            </div>
            <small>{token.name}</small>
          </div>
        </div>

        <div className="asset-candidate-badges">
          <span
            className={`asset-risk-badge risk-${risk.level}`}
            title={pick(
              '仅表示可检测的链上技术风险，不代表投资质量或上涨概率',
              'Reflects detectable on-chain technical checks only, not investment advice',
            )}
          >
            {pick(`检查 ${risk.score}/100`, `Check ${risk.score}/100`)}
          </span>
          {stats.priceChangePct !== null && (
            <span className={`asset-change-pill ${changeTone(stats.priceChangePct)}`}>
              24h {formatSignedPct(stats.priceChangePct)}
            </span>
          )}
        </div>
      </div>

      <dl className="asset-candidate-metrics">
        <div>
          <dt>{pick('价格', 'Price')}</dt>
          <dd>{formatCompactUsd(token.price_usd)}</dd>
        </div>
        <div>
          <dt>{pick('24h 成交量', '24h Vol')}</dt>
          <dd>{formatCompactUsd(stats.volume24hUsd)}</dd>
        </div>
        <div>
          <dt>{pick('流动性', 'Liquidity')}</dt>
          <dd>{formatCompactUsd(token.liquidity_usd)}</dd>
        </div>
        <div>
          <dt>{pick('市值', 'Market Cap')}</dt>
          <dd>{formatCompactUsd(token.market_cap_usd)}</dd>
        </div>
      </dl>

      {stats.buyPressurePct !== null && (
        <div className="asset-flow-block">
          <div className="asset-flow-labels">
            <span className="is-buy">
              {pick(
                `24h 买盘 ${stats.buyPressurePct.toFixed(0)}%`,
                `24h Buy ${stats.buyPressurePct.toFixed(0)}%`,
              )}
            </span>
            <span className="is-sell">
              {pick(
                `卖盘 ${(100 - stats.buyPressurePct).toFixed(0)}%`,
                `Sell ${(100 - stats.buyPressurePct).toFixed(0)}%`,
              )}
            </span>
          </div>
          <div className="asset-flow-bar" aria-hidden="true">
            <div
              className="asset-flow-buy"
              style={{ width: `${stats.buyPressurePct}%` }}
            />
            <div
              className="asset-flow-sell"
              style={{ width: `${100 - stats.buyPressurePct}%` }}
            />
          </div>
        </div>
      )}

      {cardSignals.length > 0 && (
        <ul className="asset-candidate-reasons">
          {cardSignals.map((signal) => (
            <li
              key={signal.text}
              className={signal.isWarning ? 'asset-signal-warning' : undefined}
            >
              {localizeDiscoveryRiskText(signal.text, locale)}
            </li>
          ))}
        </ul>
      )}

      <div className="asset-candidate-actions">
        <button type="button" onClick={() => onSelect(candidate)}>
          {pick('查看详情', 'Details')}
        </button>
        {quoteAction && (
          <Link to="/chat" state={quoteAction}>
            {quoteAction.label}
          </Link>
        )}
        <button
          type="button"
          className={`asset-compare-toggle${isInCompare ? ' is-selected' : ''}`}
          disabled={compareDisabled}
          aria-pressed={isInCompare}
          title={
            compareDisabled
              ? pick('最多同时对比 2 个代币', 'Select up to 2 tokens to compare')
              : isInCompare
                ? pick('点击取消加入对比', 'Remove from comparison')
                : pick('加入对比清单', 'Add to comparison')
          }
          onClick={() => onToggleCompare(token)}
        >
          {isInCompare ? pick('✓ 已选', '✓ Added') : pick('+ 对比', '+ Compare')}
        </button>
        <button
          type="button"
          className="asset-candidate-mint-btn"
          title={pick(`点击复制 ${token.mint}`, `Click to copy ${token.mint}`)}
          onClick={() => void onCopyMint(token.mint)}
        >
          {copiedMint === token.mint
            ? pick('已复制', 'Copied')
            : `${token.mint.slice(0, 4)}…${token.mint.slice(-4)}`}
        </button>
      </div>
    </article>
  );
}
