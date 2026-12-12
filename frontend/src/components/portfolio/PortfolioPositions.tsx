import type { PortfolioController } from '../../hooks/usePortfolioController';
import { StakePositionAction } from '../StakePositionAction';
import { TokenAvatar } from '../TokenAvatar';
import { formatUsd, NATIVE_STAKE_ACTIONS_ENABLED } from './format';

export function PortfolioPositions({ controller }: { controller: PortfolioController }) {
  const {
    depositAddress,
    positionAmountSummary,
    positionHeading,
    positionRows,
    positionTotalUsd,
    refreshAfterStakeAction,
  } = controller;
  return (<>{positionRows.length > 0 && (
    <section className="portfolio-position-section" aria-labelledby="portfolio-position-title">
      <div className="portfolio-section-head portfolio-position-head">
        <div>
          <h3 id="portfolio-position-title" className="portfolio-section-title">
            {positionHeading}（{positionRows.length}）
          </h3>
          <p className="portfolio-section-note">
            {positionRows.length} 个独立质押账户，余额包含租金储备，不计入钱包可用余额
          </p>
        </div>
        {positionAmountSummary && (
          <strong className="portfolio-position-total">
            合计 {positionAmountSummary}
          </strong>
        )}
      </div>

      <div className="portfolio-table-card portfolio-position-table-card">
        <div className="portfolio-table-wrap">
          <table className="portfolio-elsa-table portfolio-position-table">
            <thead>
              <tr>
                <th>质押资产</th>
                <th>账户余额</th>
                <th>价值（美元）</th>
                <th>APY</th>
                <th>状态</th>
                <th>操作</th>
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
                    {row.delegatedAmountLabel && <small className="portfolio-position-detail">委托记录 {row.delegatedAmountLabel}</small>}
                    {row.rentReserveLabel && <small className="portfolio-position-detail">含租金储备 {row.rentReserveLabel}</small>}
                  </td>
                  <td className="portfolio-num">{row.usd === undefined ? '—' : formatUsd(row.usd)}</td>
                  <td className="portfolio-num portfolio-apy">{row.apy ? `${row.apy}%` : '暂未提供'}</td>
                  <td>
                    <span className={String(row.status || '').toLowerCase() === 'active'
                      ? 'position-status position-status-active'
                      : 'position-status'}>
                      {row.statusLabel}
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
                        title="原生质押解除与提取功能尚在内测，当前仅展示链上仓位"
                      >
                        管理功能内测中
                      </span>
                    ) : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
            <tfoot>
              <tr>
                <td>账户余额合计</td>
                <td className="portfolio-num">{positionAmountSummary || '—'}</td>
                <td className="portfolio-num">{formatUsd(positionTotalUsd)}</td>
                <td colSpan={3} />
              </tr>
            </tfoot>
          </table>
        </div>
      </div>
    </section>
  )}</>);
}
