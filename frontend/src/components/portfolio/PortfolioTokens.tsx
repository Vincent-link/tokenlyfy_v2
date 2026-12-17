import type { PortfolioController } from '../../hooks/usePortfolioController';
import { useI18n } from '../../i18n/I18nContext';
import { portfolioSellAsset, SOL_MINT } from '../../lib/portfolioSwapEntry';
import { TokenAvatar } from '../TokenAvatar';
import { formatAmount, formatSignedUsd, formatTokenPrice, formatUsd, shortAddress, sourceClass, sourceLabel } from './format';

export function PortfolioTokens({ controller }: { controller: PortfolioController }) {
  const { locale, pick } = useI18n();
  const {
    analyticsByMint,
    displayedTokenRows,
    hiddenTokenCount,
    loading,
    navigate,
    setShowDust,
    setTokensExpanded,
    showDust,
    summary,
    tokenListCanExpand,
    tokenRows,
    tokenTotalUsd,
    tokensExpanded,
  } = controller;
  return (
    <>
      <div className="portfolio-section-head">
        <div>
          <h3 className="portfolio-section-title">
            {pick(`代币（${tokenRows.length}）`, `Tokens (${tokenRows.length})`)}
          </h3>
          {hiddenTokenCount > 0 && (
            <p className="portfolio-section-note">
              {pick(
                `另有 ${hiddenTokenCount} 个小额资产已折叠`,
                `${hiddenTokenCount} small-balance token(s) collapsed`,
              )}
            </p>
          )}
        </div>
        <div className="portfolio-token-controls">
          {tokenListCanExpand && (
            <button
              type="button"
              className="portfolio-list-toggle"
              aria-controls="portfolio-token-list"
              aria-expanded={tokensExpanded}
              onClick={() => setTokensExpanded((value) => !value)}
            >
              {tokensExpanded
                ? pick('收起', 'Collapse')
                : pick(`展开全部（${tokenRows.length}）`, `Show All (${tokenRows.length})`)}
              <span aria-hidden>{tokensExpanded ? '↑' : '↓'}</span>
            </button>
          )}
          <label className="portfolio-dust-toggle">
            <input type="checkbox" checked={showDust} onChange={(e) => setShowDust(e.target.checked)} />
            <span>{pick('尘埃代币', 'Show Dust')}</span>
          </label>
        </div>
      </div>

      {tokenRows.length === 0 && !loading && (
        <pre className="portfolio-fallback">
          {summary || pick('暂无链上数据，请确认已连接钱包并刷新。', 'No on-chain token data yet. Ensure your wallet is connected and refresh.')}
        </pre>
      )}

      <div className="portfolio-table-card portfolio-token-table-card">
        <div
          id="portfolio-token-list"
          className={`portfolio-token-scroll${tokensExpanded ? ' is-expanded' : ''}`}
        >
          <table className="portfolio-elsa-table portfolio-token-table">
            <thead>
              <tr>
                <th>{pick('代币', 'Token')}</th>
                <th>{pick('余额', 'Balance')}</th>
                <th>{pick('价值（美元）', 'Value (USD)')}</th>
                <th>{pick('成本均价', 'Avg Cost')}</th>
                <th>{pick('未实现盈亏', 'Unrealized PnL')}</th>
                <th>{pick('来源', 'Source')}</th>
              </tr>
            </thead>
            <tbody>
              {displayedTokenRows.map((row) => {
                const tokenAnalytics = analyticsByMint.get(row.mint || (row.kind === 'native' ? SOL_MINT : ''));
                const sellAsset = portfolioSellAsset(row.chainKey, {
                  kind: row.kind, symbol: row.symbol, mint: row.mint, amount_human: row.amount,
                });
                return (
                  <tr key={row.id}>
                    <td>
                      <div className="portfolio-token-cell">
                        <TokenAvatar src={row.logo} label={row.symbol} />
                        <div>
                          <div className="portfolio-token-symbol">
                            {row.symbol}
                            {sellAsset && (
                              <button
                                type="button"
                                className="portfolio-token-quote"
                                onClick={() =>
                                  navigate('/chat', {
                                    state: {
                                      draftMessage: pick(
                                        `我想卖出 ${row.symbol}，请先给我报价`,
                                        `I want to sell ${row.symbol} — please show me a quote first`,
                                      ),
                                      selected_assets: [sellAsset],
                                    },
                                  })
                                }
                              >
                                {pick('卖出报价', 'Sell Quote')}
                              </button>
                            )}
                          </div>
                          <div className="portfolio-token-network">
                            {row.name && row.name.toUpperCase() !== row.symbol.toUpperCase() && (
                              <><span>{row.name}</span><span aria-hidden> · </span></>
                            )}
                            <span>{row.network}</span>
                            {row.mint && (
                              <>
                                <span aria-hidden> · </span>
                                <span className="portfolio-token-mint" title={row.mint}>
                                  {shortAddress(row.mint)}
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="portfolio-num">{formatAmount(row.amount, row.symbol)}</td>
                    <td className="portfolio-num">{row.usd === undefined ? '—' : formatUsd(row.usd)}</td>
                    <td className="portfolio-num">
                      {tokenAnalytics?.cost_basis_status === 'not_applicable'
                        ? '—'
                        : tokenAnalytics?.average_cost_usd != null
                          ? formatTokenPrice(tokenAnalytics.average_cost_usd)
                          : pick('成本未知', 'Unknown')}
                    </td>
                    <td
                      className={`portfolio-num ${(tokenAnalytics?.unrealized_pnl_usd || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'}`}
                      title={
                        tokenAnalytics?.cost_basis_status === 'partial'
                          ? pick('仅计算已知成本部分', 'Calculated on known cost basis only')
                          : undefined
                      }
                    >
                      {tokenAnalytics?.unrealized_pnl_usd == null
                        ? '—'
                        : `${formatSignedUsd(tokenAnalytics.unrealized_pnl_usd)}${
                            tokenAnalytics.pnl_percent == null
                              ? ''
                              : ` (${tokenAnalytics.pnl_percent > 0 ? '+' : ''}${tokenAnalytics.pnl_percent.toFixed(1)}%)`
                          }`}
                    </td>
                    <td>
                      <span className={sourceClass(tokenAnalytics?.source)}>
                        {sourceLabel(tokenAnalytics?.source, locale)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {tokenRows.length > 0 && (
          <div className="portfolio-token-summary">
            <span>{pick('已计价资产总计', 'Priced Tokens Total')}</span>
            <strong>{formatUsd(tokenTotalUsd)}</strong>
          </div>
        )}
      </div>
    </>
  );
}
