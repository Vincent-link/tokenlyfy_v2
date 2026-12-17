import {
  SWAP_PREPARE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_REQUEST_TIMEOUT_MS,
  SWAP_QUOTE_TTL_MS,
} from '../../api/swap';
import type { SwapController } from '../../hooks/useSwapController';
import { useI18n } from '../../i18n/I18nContext';
import { swapQuoteRefreshLabel } from '../../lib/swapErrorPolicy';
import { formatSlippageBps, SLIPPAGE_OPTIONS_BPS } from './format';
import { SwapQuoteDetails } from './SwapQuoteDetails';

export function SwapReviewBody({ controller }: { controller: SwapController }) {
  const { locale, pick } = useI18n();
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
  return (
    <>
      {!readOnly && expanded && (
        <div className="chat-swap-review-body">
          {loading && !confirming && (
            <div className="chat-swap-quote-loading" role="status">
              <span>
                {pick(
                  `正在获取报价并检查当前钱包的交易路线（已等待 ${requestWaitSeconds} 秒，最多 ${Math.floor(SWAP_QUOTE_REQUEST_TIMEOUT_MS / 1000)} 秒）…`,
                  `Fetching quote and validating route (${requestWaitSeconds}s / max ${Math.floor(SWAP_QUOTE_REQUEST_TIMEOUT_MS / 1000)}s)…`,
                )}
              </span>
              <button type="button" onClick={cancelQuote}>
                {pick('停止等待', 'Cancel')}
              </button>
            </div>
          )}
          {preparing && (
            <div className="chat-swap-quote-loading" role="status">
              <span>
                {pick(
                  `正在准备待签名交易（已等待 ${requestWaitSeconds} 秒，最多 ${Math.floor(SWAP_PREPARE_REQUEST_TIMEOUT_MS / 1000)} 秒）…`,
                  `Preparing transaction (${requestWaitSeconds}s / max ${Math.floor(SWAP_PREPARE_REQUEST_TIMEOUT_MS / 1000)}s)…`,
                )}
              </span>
              <button type="button" onClick={cancelPrepare}>
                {pick('停止等待', 'Cancel')}
              </button>
            </div>
          )}
          {signing && (
            <p className="chat-swap-review-hint subtle small">
              {walletSigned
                ? pick(
                    '钱包已签名，正在提交并核对链上结果，请勿重复提交。',
                    'Signed — submitting and reconciling on-chain state. Do not resubmit.',
                  )
                : pick(
                    `已请求 ${signingWalletName} 签名，请检查钱包弹窗；30 秒未响应会自动结束等待。`,
                    `Requested signature from ${signingWalletName} — check your wallet popup (times out in 30s).`,
                  )}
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
              {pick(
                `按最大可用 ${suggestedAmount} ${input.symbol} 更新报价`,
                `Update quote to max ${suggestedAmount} ${input.symbol}`,
              )}
            </button>
          )}
          {(errorCode === 'INSUFFICIENT_NATIVE_FEE' || errorCode === 'INSUFFICIENT_SOL_RESERVE') && (
            <div className="chat-swap-wallet-notice" role="status">
              <span>
                {errorCode === 'INSUFFICIENT_SOL_RESERVE'
                  ? pick(
                      '本次支付会让剩余 SOL 不足以完成交易；请降低支付数量或充值 SOL。',
                      'This amount leaves insufficient SOL for fees — reduce the amount or deposit SOL.',
                    )
                  : pick(
                      '代币余额足够，但需要补充 SOL 支付网络费；减少输入代币数量通常无法解决。',
                      'Token balance is sufficient, but more SOL is needed to pay network fees.',
                    )}
              </span>
              {onRequestDeposit && (
                <button type="button" onClick={onRequestDeposit}>
                  {pick('充值 SOL', 'Deposit SOL')}
                </button>
              )}
              <button type="button" disabled={interactionBlocked || balanceLoading || loading || confirming} onClick={recheckBalance}>
                {balanceLoading || loading
                  ? pick('检测中…', 'Checking…')
                  : pick('重新检测余额并报价', 'Re-check Balance & Quote')}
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
              {error
                ? locale === 'en'
                  ? 'Retry Quote'
                  : swapQuoteRefreshLabel(errorCode, errorDetails || undefined)
                : pick('获取新报价', 'Get New Quote')}
            </button>
          )}

          {walletConnectionState === 'disconnected' && (
            <div className="chat-swap-wallet-notice" role="status">
              <span>
                {pick(
                  '登录会话有效，但交易签名钱包尚未连接。',
                  'Session active, but your signing wallet is not connected.',
                )}
              </span>
              <button
                type="button"
                disabled={walletConnect.connecting}
                onClick={() => void connectSigningWallet()}
              >
                {walletConnect.connecting
                  ? pick('连接中…', 'Connecting…')
                  : pick('连接 Solana 钱包', 'Connect Solana Wallet')}
              </button>
            </div>
          )}

          {walletConnectionState === 'mismatch' && (
            <p className="chat-swap-review-error">
              {pick(
                `当前钱包 ${walletAddress?.slice(0, 4)}…${walletAddress?.slice(-4)} 与登录账户 ${sessionAddress?.slice(0, 4)}…${sessionAddress?.slice(-4)} 不一致，已禁止签名。`,
                `Connected wallet ${walletAddress?.slice(0, 4)}…${walletAddress?.slice(-4)} does not match signed-in account ${sessionAddress?.slice(0, 4)}…${sessionAddress?.slice(-4)}; signing disabled.`,
              )}
            </p>
          )}

          {quoteExpired && !preparedOrder && !submissionBlockCode && (
            <p className="chat-swap-review-warn">
              {pick(
                `报价已超过 ${Math.floor(SWAP_QUOTE_TTL_MS / 1000)} 秒，请先刷新报价再准备交易。`,
                `Quote is older than ${Math.floor(SWAP_QUOTE_TTL_MS / 1000)}s — refresh before preparing.`,
              )}
            </p>
          )}

          {preparedOrder && !preparedOrderExpired && !signing && (
            <div className="chat-swap-wallet-notice ready" role="status">
              <span>
                {pick(
                  `交易内容与链上模拟已通过校验。请核对下方金额和收款钱包，再点击按钮唤起 ${signingWalletName}。`,
                  `Transaction validation and RPC simulation passed. Review amounts & recipient below, then click to sign with ${signingWalletName}.`,
                )}
              </span>
            </div>
          )}

          {preparedOrderExpired && !signing && (
            <p className="chat-swap-review-warn">
              {pick('待签名交易已过期，请重新准备最新交易。', 'Unsigned transaction expired — prepare a fresh one.')}
            </p>
          )}

          {!done && !pendingConfirmation && !invalidatedReason && (
            <div className="chat-swap-review-slippage" role="group" aria-label={pick('滑点容忍', 'Slippage tolerance')}>
              <span className="chat-swap-review-slippage-label">{pick('滑点', 'Slippage')}</span>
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
      )}
    </>
  );
}
