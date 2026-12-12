import {
  SWAP_PREPARE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_TTL_MS
} from '../../api/swap';
import type { SwapController } from '../../hooks/useSwapController';
import { swapQuoteRefreshLabel } from '../../lib/swapErrorPolicy';
import { formatSlippageBps, SLIPPAGE_OPTIONS_BPS } from './format';
import { SwapQuoteDetails } from './SwapQuoteDetails';

export function SwapReviewBody({ controller }: { controller: SwapController }) {
  const {
    adjustToAvailableBalance,
    balanceLoading,
    canAdjustBalanceError,
    cancelPrepare,
    cancelQuote,
    confirming,
    connectSigningWallet,
    currentQuoteCanBeDisplayed,
    done,
    error,
    errorCode,
    errorDetails,
    expanded,
    input,
    interactionBlocked,
    invalidatedReason,
    loadPreview,
    loading,
    onRequestDeposit,
    onSlippageChange,
    pendingConfirmation,
    preparedOrder,
    preparedOrderExpired,
    preparing,
    quoteExpired,
    readOnly,
    recheckBalance,
    requestWaitSeconds,
    sessionAddress,
    signing,
    signingWalletName,
    slippageBps,
    submissionBlockCode,
    suggestedAmount,
    tokenLoading,
    walletAddress,
    walletConnect,
    walletConnectionState,
    walletSigned,
  } = controller;
  return (<>{!readOnly && expanded && (
    <div className="chat-swap-review-body">
      {loading && !confirming && (
        <div className="chat-swap-quote-loading" role="status">
          <span>
            正在获取报价并检查当前钱包的交易路线（已等待 {requestWaitSeconds} 秒，最多 {Math.floor(SWAP_QUOTE_REQUEST_TIMEOUT_MS / 1000)} 秒）…
          </span>
          <button type="button" onClick={cancelQuote}>停止等待</button>
        </div>
      )}
      {preparing && (
        <div className="chat-swap-quote-loading" role="status">
          <span>
            正在准备待签名交易（已等待 {requestWaitSeconds} 秒，最多 {Math.floor(SWAP_PREPARE_REQUEST_TIMEOUT_MS / 1000)} 秒）…
          </span>
          <button type="button" onClick={cancelPrepare}>停止等待</button>
        </div>
      )}
      {signing && (
        <p className="chat-swap-review-hint subtle small">
          {walletSigned ? '钱包已签名，正在提交并核对链上结果，请勿重复提交。'
            : `已请求 ${signingWalletName} 签名，请检查钱包弹窗；30 秒未响应会自动结束等待。`}
        </p>
      )}

      {error && <p className="chat-swap-review-error">{error}</p>}
      {error && canAdjustBalanceError && input && (
        <button
          type="button"
          className="chat-swap-review-btn secondary chat-swap-balance-recovery"
          disabled={interactionBlocked || confirming || suggestedAmount === '0'}
          onClick={adjustToAvailableBalance}
        >
          按最大可用 {suggestedAmount} {input.symbol} 更新报价
        </button>
      )}
      {(errorCode === 'INSUFFICIENT_NATIVE_FEE' || errorCode === 'INSUFFICIENT_SOL_RESERVE') && (
        <div className="chat-swap-wallet-notice" role="status">
          <span>
            {errorCode === 'INSUFFICIENT_SOL_RESERVE'
              ? '本次支付会让剩余 SOL 不足以完成交易；请降低支付数量或充值 SOL。'
              : '代币余额足够，但需要补充 SOL 支付网络费；减少输入代币数量通常无法解决。'}
          </span>
          {onRequestDeposit && (
            <button type="button" onClick={onRequestDeposit}>充值 SOL</button>
          )}
          <button type="button" disabled={interactionBlocked || balanceLoading || loading || confirming} onClick={recheckBalance}>
            {balanceLoading || loading ? '检测中…' : '重新检测余额并报价'}
          </button>
        </div>
      )}
      {!currentQuoteCanBeDisplayed && !loading && !confirming && !done && !pendingConfirmation && !invalidatedReason && (
        <button
          type="button"
          className="chat-swap-review-btn secondary"
          disabled={tokenLoading}
          onClick={() => void loadPreview()}
        >
          {error ? swapQuoteRefreshLabel(errorCode, errorDetails || undefined) : '获取新报价'}
        </button>
      )}

      {walletConnectionState === 'disconnected' && (
        <div className="chat-swap-wallet-notice" role="status">
          <span>登录会话有效，但交易签名钱包尚未连接。</span>
          <button
            type="button"
            disabled={walletConnect.connecting}
            onClick={() => void connectSigningWallet()}
          >
            {walletConnect.connecting ? '连接中…' : '连接 Solana 钱包'}
          </button>
        </div>
      )}

      {walletConnectionState === 'mismatch' && (
        <p className="chat-swap-review-error">
          当前钱包 {walletAddress?.slice(0, 4)}…{walletAddress?.slice(-4)} 与登录账户
          {' '}{sessionAddress?.slice(0, 4)}…{sessionAddress?.slice(-4)} 不一致，已禁止签名。
        </p>
      )}

      {quoteExpired && !preparedOrder && !submissionBlockCode && (
        <p className="chat-swap-review-warn">
          报价已超过 {Math.floor(SWAP_QUOTE_TTL_MS / 1000)} 秒，请先刷新报价再准备交易。
        </p>
      )}

      {preparedOrder && !preparedOrderExpired && !signing && (
        <div className="chat-swap-wallet-notice ready" role="status">
          <span>交易内容与链上模拟已通过校验。请核对下方金额和收款钱包，再点击按钮唤起 {signingWalletName}。</span>
        </div>
      )}

      {preparedOrderExpired && !signing && (
        <p className="chat-swap-review-warn">待签名交易已过期，请重新准备最新交易。</p>
      )}

      {!done && !pendingConfirmation && !invalidatedReason && (
        <div className="chat-swap-review-slippage" role="group" aria-label="滑点容忍">
          <span className="chat-swap-review-slippage-label">滑点</span>
          <div className="chat-swap-review-slippage-opts">
            {SLIPPAGE_OPTIONS_BPS.map((bps) => (
              <button
                key={bps}
                type="button"
                className={
                  bps === slippageBps
                    ? 'chat-swap-review-slippage-btn active'
                    : 'chat-swap-review-slippage-btn'
                }
                disabled={interactionBlocked || loading || confirming || done}
                onClick={() => onSlippageChange(bps)}
              >
                {formatSlippageBps(bps)}
              </button>
            ))}
          </div>
        </div>

      )}

      <SwapQuoteDetails controller={controller} />
    </div>
  )}</>);
}
