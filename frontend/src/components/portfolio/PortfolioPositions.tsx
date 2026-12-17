import type { PortfolioController } from '../../hooks/usePortfolioController';
import { useI18n } from '../../i18n/I18nContext';
import { positionStatusLabel } from '../../lib/portfolioPositions';
import { StakePositionAction } from '../StakePositionAction';
import { TokenAvatar } from '../TokenAvatar';
import { formatUsd, NATIVE_STAKE_ACTIONS_ENABLED } from './format';

export function PortfolioPositions({ controller }: { controller: PortfolioController }) {
  const { locale, pick } = useI18n();
  const {
    depositAddress,
    positionAmountSummary,
    positionHeading,
    positionRows,
    positionTotalUsd,
    refreshAfterStakeAction,
  } = controller;
  const heading =
    locale === 'en'
      ? positionHeading.includes('质押')
        ? 'Native Staking'
        : 'On-Chain Positions'
      : positionHeading;

  const localizeStatus = (row: (typeof positionRows)[number]): string => {
    if (locale !== 'en') return row.statusLabel;
    if (row.statusIsEstimated) return 'Status Pending';
    switch (String(row.status || '').trim().toLowerCase()) {
      case 'active':
        return 'Active';
      case 'inactive':
        return 'Inactive / Deactivated';
      case 'activating':
        return 'Activating';
      case 'deactivating':
        return 'Deactivating';
      default:
        return row.status || positionStatusLabel(row.status);
    }
  };

  return (
    <>
      {positionRows.length > 0 && (
        <section className="portfolio-position-section" aria-labelledby="portfolio-position-title">
          <div className="portfolio-section-head portfolio-position-head">
            <div>
              <h3 id="portfolio-position-title" className="portfolio-section-title">
                {pick(`${heading}（${positionRows.length}）`, `${heading} (${positionRows.length})`)}
              </h3>
              <p className="portfolio-section-note">
                {pick(
                  `${positionRows.length} 个独立质押账户，余额包含租金储备，不计入钱包可用余额`,
                  `${positionRows.length} stake account(s) — balances include rent reserve and are excluded from spendable SOL`,
                )}
              </p>
            </div>
            {positionAmountSummary && (
              <strong className="portfolio-position-total">
                {pick(`合计 ${positionAmountSummary}`, `Total ${positionAmountSummary}`)}
              </strong>
            )}
          </div>

          <div className="portfolio-table-card portfolio-position-table-card">
            <div className="portfolio-table-wrap">
              <table className="portfolio-elsa-table portfolio-position-table">
                <thead>
                  <tr>
                    <th>{pick('质押资产', 'Staked Asset')}</th>
                    <th>{pick('账户余额', 'Account Balance')}</th>
                    <th>{pick('价值（美元）', 'Value (USD)')}</th>
                    <th>APY</th>
                    <th>{pick('状态', 'Status')}</th>
                    <th>{pick('操作', 'Action')}</th>
                  </tr>
                </thead>
                <tbody>
                  {positionRows.map((row) => (
                    <tr key={row.id}>
                      <td>
                        <div className="portfolio-token-cell">
                          <TokenAvatar label={row.symbol} />
                          <div>
                            <div className="portfolio-token-symbol">{row.symbol}</div>
                            <div
                              className="portfolio-token-network"
                              title={row.accountAddress || undefined}
                            >
                              {row.subtitle}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="portfolio-num">
                        {row.amountLabel}
                        {row.delegatedAmountLabel && (
                          <small className="portfolio-position-detail">
                            {pick(`委托记录 ${row.delegatedAmountLabel}`, `Delegated ${row.delegatedAmountLabel}`)}
                          </small>
                        )}
                        {row.rentReserveLabel && (
                          <small className="portfolio-position-detail">
                            {pick(`含租金储备 ${row.rentReserveLabel}`, `Incl. rent ${row.rentReserveLabel}`)}
                          </small>
                        )}
                      </td>
                      <td className="portfolio-num">{row.usd === undefined ? '—' : formatUsd(row.usd)}</td>
                      <td className="portfolio-num portfolio-apy">
                        {row.apy ? `${row.apy}%` : pick('暂未提供', 'N/A')}
                      </td>
                      <td>
                        <span
                          className={
                            String(row.status || '').toLowerCase() === 'active'
                              ? 'position-status position-status-active'
                              : 'position-status'
                          }
                        >
                          {localizeStatus(row)}
                        </span>
                      </td>
                      <td>
                        {row.accountAddress && NATIVE_STAKE_ACTIONS_ENABLED ? (
                          <StakePositionAction
                            position={row}
                            expectedWalletAddress={depositAddress || undefined}
                            onSubmitted={refreshAfterStakeAction}
                          />
                        ) : row.accountAddress ? (
                          <span
                            className="portfolio-stake-disabled"
                            title={pick(
                              '原生质押解除与提取功能尚在内测，当前仅展示链上仓位',
                              'Native stake deactivation & withdrawal are in beta; currently view-only',
                            )}
                          >
                            {pick('管理功能内测中', 'Management in beta')}
                          </span>
                        ) : (
                          '—'
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td>{pick('账户余额合计', 'Total Balance')}</td>
                    <td className="portfolio-num">{positionAmountSummary || '—'}</td>
                    <td className="portfolio-num">{formatUsd(positionTotalUsd)}</td>
                    <td colSpan={3} />
                  </tr>
                </tfoot>
              </table>
            </div>
          </div>
        </section>
      )}
    </>
  );
}
