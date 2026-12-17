import type { SwapController } from '../../hooks/useSwapController';
import { useI18n } from '../../i18n/I18nContext';
import { localizeDiscoveryRiskText } from '../../i18n';
import {
  formatPercent,
  formatSlippageBps,
  priceImpactTone,
  tokenRiskScoreTone,
} from './format';
import { SwapReviewActions } from './SwapReviewActions';

export function SwapQuoteDetails({ controller }: { controller: SwapController }) {
  const { locale, pick } = useI18n();
  const {
    currentQuoteCanBeDisplayed,
    done,
    highPriceImpact,
    inSym,
    lowTokenCheckScore,
    now,
    outSym,
    preparedOrder,
    preparedOrderExpired,
    preview,
    quoteAgeSec,
    quoteExpired,
    quotedAt,
    reviewedCosts,
    severeSwapRisk,
    slippageBps,
  } = controller;
  const impactTone = priceImpactTone(preview?.priceImpactPct);
  const riskTone = tokenRiskScoreTone(preview?.risk?.score);
  return (
    <>
      {currentQuoteCanBeDisplayed && preview?.input && preview.output && (
        <>
          <dl className="chat-swap-review-details">
            <div>
              <dt>{pick('支付', 'Pay')}</dt>
              <dd>
                {preview.input.amount} {inSym}
              </dd>
            </div>
            <div>
              <dt>{pick('预计到账', 'Est. Receive')}</dt>
              <dd>
                {preview.output.amount} {outSym}
              </dd>
            </div>
            <div>
              <dt>{pick('最少到账', 'Min. Receive')}</dt>
              <dd>{preview.minimumReceived || '—'}</dd>
            </div>
            <div>
              <dt>{pick('滑点容忍', 'Slippage')}</dt>
              <dd>{formatSlippageBps(slippageBps)}</dd>
            </div>
            <div>
              <dt>{pick('价格影响', 'Price Impact')}</dt>
              <dd className={impactTone !== 'normal' ? `is-${impactTone}` : undefined}>
                {formatPercent(preview.priceImpactPct)}
              </dd>
            </div>
            {preview.risk && (
              <div>
                <dt>{pick('代币技术检查', 'Token Tech Check')}</dt>
                <dd className={riskTone !== 'normal' ? `is-${riskTone}` : undefined}>
                  {preview.risk.score}/100
                </dd>
              </div>
            )}
            <div>
              <dt>{pick('网络费（估）', 'Est. Network Fee')}</dt>
              <dd>
                {reviewedCosts
                  ? `${reviewedCosts.networkFeeLamports / 1_000_000_000} SOL`
                  : preview.networkFeeUsd
                    ? `$${preview.networkFeeUsd}`
                    : pick('以钱包确认页为准', 'Shown in wallet prompt')}
              </dd>
            </div>
            {reviewedCosts && (
              <div>
                <dt>{pick('交易检查', 'Pre-Sign Check')}</dt>
                <dd>{pick('已通过链上模拟', 'RPC simulation passed')}</dd>
              </div>
            )}
            {reviewedCosts?.accountRentLamports != null && reviewedCosts.accountRentLamports > 0 && (
              <div>
                <dt>{pick('创建账户需预留', 'Account Rent Reserve')}</dt>
                <dd>
                  {reviewedCosts.accountRentLamports / 1_000_000_000} SOL
                  {pick('（租金）', ' (rent)')}
                </dd>
              </div>
            )}
            {reviewedCosts?.refundableRentLamports != null && reviewedCosts.refundableRentLamports > 0 && (
              <div>
                <dt>{pick('交易后退回租金', 'Refundable Rent')}</dt>
                <dd>{reviewedCosts.refundableRentLamports / 1_000_000_000} SOL</dd>
              </div>
            )}
            {reviewedCosts?.existingWrappedSolLamports != null && reviewedCosts.existingWrappedSolLamports > 0 && (
              <div>
                <dt>{pick('另转回已有 WSOL', 'Unwrapped WSOL Returned')}</dt>
                <dd>
                  {reviewedCosts.existingWrappedSolLamports / 1_000_000_000} SOL
                  {pick('（不计入兑换到账）', ' (excluded from swap output)')}
                </dd>
              </div>
            )}
            {preview.validation && (
              <div>
                <dt>{pick('收款钱包', 'Recipient Wallet')}</dt>
                <dd title={preview.validation.wallet}>
                  {preview.validation.wallet.slice(0, 8)}…{preview.validation.wallet.slice(-8)}
                  {pick('（当前钱包）', ' (this wallet)')}
                </dd>
              </div>
            )}
            <div>
              <dt>{pick('路由/平台总费率', 'Route / Platform Fee')}</dt>
              <dd>
                {preview.feeBps ?? 0} bps ({preview.feePercent ?? 0}%)
              </dd>
            </div>
            {preview.tokenlyfyFeeApplied && (
              <div>
                <dt>{pick('其中 Noa 服务费', 'Incl. Noa Service Fee')}</dt>
                <dd>
                  {preview.tokenlyfyFeeBps ?? 0} bps ({preview.tokenlyfyFeePercent ?? 0}%)
                </dd>
              </div>
            )}
            {quotedAt != null && !done && (
              <div>
                <dt>{preparedOrder ? pick('签名有效期', 'Sign Window') : pick('报价年龄', 'Quote Age')}</dt>
                <dd className={quoteExpired ? 'chat-swap-review-stale' : undefined}>
                  {preparedOrder
                    ? preparedOrderExpired
                      ? pick('已过期', 'Expired')
                      : pick(
                          `剩余 ${Math.max(0, Math.ceil((preparedOrder.expiresAtMs - 1500 - now) / 1000))}s`,
                          `${Math.max(0, Math.ceil((preparedOrder.expiresAtMs - 1500 - now) / 1000))}s left`,
                        )
                    : quoteExpired
                      ? pick(`已过期（${quoteAgeSec}s）`, `Expired (${quoteAgeSec}s)`)
                      : `${quoteAgeSec}s`}
                </dd>
              </div>
            )}
          </dl>

          {preview.risk && preview.risk.warnings.length > 0 && (
            <p className="chat-swap-review-warn">
              {pick('风险提示：', 'Risk warnings: ')}
              {preview.risk.warnings
                .slice(0, 2)
                .map((warning) => localizeDiscoveryRiskText(warning, locale))
                .join(pick('；', '; '))}
            </p>
          )}
          {severeSwapRisk && (
            <p className="chat-swap-review-danger" role="alert">
              {highPriceImpact && lowTokenCheckScore
                ? pick(
                    `高风险提示：价格影响高达 ${formatPercent(preview.priceImpactPct)}，且技术检查分偏低（${preview.risk?.score}/100）。请核对预计到账、最少到账和风险项后再决定是否继续。`,
                    `High risk: price impact is ${formatPercent(preview.priceImpactPct)} and token tech check is ${preview.risk?.score}/100. Verify expected output, minimum received, and warnings before signing.`,
                  )
                : highPriceImpact
                  ? pick(
                      `高价格影响预警（${formatPercent(preview.priceImpactPct)}）。系统不会替你阻止交易，请确认预计到账、最少到账和退出流动性后再签名。`,
                      `High price impact (${formatPercent(preview.priceImpactPct)}). Verify expected output, minimum received, and exit liquidity before signing.`,
                    )
                  : pick(
                      `高风险代币提示：技术检查分偏低（${preview.risk?.score}/100）。请仔细核对上方警告与流动性后再决定是否签名。`,
                      `Low token check score (${preview.risk?.score}/100). Review warnings and liquidity carefully before signing.`,
                    )}
            </p>
          )}

          <SwapReviewActions controller={controller} />
        </>
      )}
    </>
  );
}
