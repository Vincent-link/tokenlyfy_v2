import type { SwapController } from '../../hooks/useSwapController';
import { formatPercent, formatSlippageBps } from './format';
import { SwapReviewActions } from './SwapReviewActions';

export function SwapQuoteDetails({ controller }: { controller: SwapController }) {
  const {
    currentQuoteCanBeDisplayed,
    done,
    highPriceImpact,
    inSym,
    now,
    outSym,
    preparedOrder,
    preparedOrderExpired,
    preview,
    quoteAgeSec,
    quoteExpired,
    quotedAt,
    reviewedCosts,
    slippageBps,
  } = controller;
  return (<>{currentQuoteCanBeDisplayed && preview?.input && preview.output && (
    <>
      <dl className="chat-swap-review-details">
        <div>
          <dt>支付</dt>
          <dd>
            {preview.input.amount} {inSym}
          </dd>
        </div>
        <div>
          <dt>预计到账</dt>
          <dd>
            {preview.output.amount} {outSym}
          </dd>
        </div>
        <div>
          <dt>最少到账</dt>
          <dd>{preview.minimumReceived || '—'}</dd>
        </div>
        <div>
          <dt>滑点容忍</dt>
          <dd>{formatSlippageBps(slippageBps)}</dd>
        </div>
        <div>
          <dt>价格影响</dt>
          <dd>{formatPercent(preview.priceImpactPct)}</dd>
        </div>
        {preview.risk && (
          <div>
            <dt>代币技术检查</dt>
            <dd>{preview.risk.score}/100</dd>
          </div>
        )}
        <div>
          <dt>网络费（估）</dt>
          <dd>{reviewedCosts
            ? `${reviewedCosts.networkFeeLamports / 1_000_000_000} SOL`
            : preview.networkFeeUsd ? `$${preview.networkFeeUsd}` : '以钱包确认页为准'}</dd>
        </div>
        {reviewedCosts && (
          <div>
            <dt>交易检查</dt>
            <dd>已通过链上模拟</dd>
          </div>
        )}
        {reviewedCosts?.accountRentLamports != null && reviewedCosts.accountRentLamports > 0 && (
          <div>
            <dt>创建账户需预留</dt>
            <dd>{reviewedCosts.accountRentLamports / 1_000_000_000} SOL（租金）</dd>
          </div>
        )}
        {reviewedCosts?.refundableRentLamports != null && reviewedCosts.refundableRentLamports > 0 && (
          <div>
            <dt>交易后退回租金</dt>
            <dd>{reviewedCosts.refundableRentLamports / 1_000_000_000} SOL</dd>
          </div>
        )}
        {reviewedCosts?.existingWrappedSolLamports != null && reviewedCosts.existingWrappedSolLamports > 0 && (
          <div>
            <dt>另转回已有 WSOL</dt>
            <dd>{reviewedCosts.existingWrappedSolLamports / 1_000_000_000} SOL（不计入兑换到账）</dd>
          </div>
        )}
        {preview.validation && (
          <div>
            <dt>收款钱包</dt>
            <dd title={preview.validation.wallet}>
              {preview.validation.wallet.slice(0, 8)}…{preview.validation.wallet.slice(-8)}（当前钱包）
            </dd>
          </div>
        )}
        <div>
          <dt>路由/平台总费率</dt>
          <dd>{preview.feeBps ?? 0} bps（{preview.feePercent ?? 0}%）</dd>
        </div>
        {preview.tokenlyfyFeeApplied && (
          <div>
            <dt>其中 Noa 服务费</dt>
            <dd>{preview.tokenlyfyFeeBps ?? 0} bps（{preview.tokenlyfyFeePercent ?? 0}%）</dd>
          </div>
        )}
        {quotedAt != null && !done && (
          <div>
            <dt>{preparedOrder ? '签名有效期' : '报价年龄'}</dt>
            <dd className={quoteExpired ? 'chat-swap-review-stale' : undefined}>
              {preparedOrder ? preparedOrderExpired ? '已过期' : `剩余 ${Math.max(0, Math.ceil((preparedOrder.expiresAtMs - 1500 - now) / 1000))}s`
                : quoteExpired ? `已过期（${quoteAgeSec}s）` : `${quoteAgeSec}s`}
            </dd>
          </div>
        )}
      </dl>

      {preview.risk && preview.risk.warnings.length > 0 && (
        <p className="chat-swap-review-warn">
          风险提示：{preview.risk.warnings.slice(0, 2).join('；')}
        </p>
      )}
      {highPriceImpact && (
        <p className="chat-swap-review-warn">
          价格影响较高（{formatPercent(preview.priceImpactPct)}）。系统不会替你阻止交易，
          请确认预计到账、最少到账和退出流动性后再签名。
        </p>
      )}


      <SwapReviewActions controller={controller} />
    </>
  )}</>);
}
