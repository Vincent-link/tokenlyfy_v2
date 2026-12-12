import type { SwapController } from '../../hooks/useSwapController';
import { swapQuoteRefreshLabel } from '../../lib/swapErrorPolicy';

export function SwapReviewActions({ controller }: { controller: SwapController }) {
  const {
    confirmDisabled,
    confirming,
    connectSigningWallet,
    done,
    interactionBlocked,
    loadPreview,
    loading,
    prepareForSignature,
    preparedCanBeSigned,
    preparedOrder,
    preparedOrderExpired,
    preparing,
    preview,
    quoteCanBePrepared,
    quoteExpired,
    signPreparedSwap,
    signing,
    signingWalletName,
    submissionBlockCode,
    submissionNotice,
    walletConnect,
    walletConnectionState,
    walletSigned,
  } = controller;
  return (<div className="chat-swap-review-actions">
    <button
      type="button"
      className="chat-swap-review-btn secondary"
      disabled={interactionBlocked || loading || confirming || done}
      onClick={() => void loadPreview()}
    >
      {loading ? '检查中…' : swapQuoteRefreshLabel(submissionBlockCode, preview?.submission?.details, '刷新报价')}
    </button>
    <button
      type="button"
      className="chat-swap-review-btn"
      disabled={
        interactionBlocked || Boolean(submissionBlockCode) || (walletConnectionState === 'disconnected'
          ? walletConnect.connecting
          : confirmDisabled)
      }
      onClick={() => {
        if (walletConnectionState === 'disconnected') {
          void connectSigningWallet();
        } else if (walletConnectionState === 'connected') {
          if (preparedCanBeSigned && preparedOrder) {
            void signPreparedSwap();
          } else if (quoteCanBePrepared) {
            void prepareForSignature();
          }
        }
      }}
      title={
        submissionNotice || (walletConnectionState === 'disconnected'
          ? '先连接与登录账户一致的 Solana 钱包'
          : walletConnectionState === 'mismatch'
            ? '当前钱包与登录账户不一致，不能交易'
            : preparedOrder && !preparedOrderExpired
              ? `由当前点击直接唤起 ${signingWalletName} 签名`
              : quoteExpired || preparedOrderExpired
                ? '当前报价已失效，请先刷新报价'
                : '根据当前报价准备新的 Jupiter 待签名交易')
      }
    >
      {submissionBlockCode
        ? submissionBlockCode === 'TRANSACTION_ROUTE_UNSUPPORTED' ? '当前路线不可交易'
          : submissionBlockCode === 'NETWORK_FEE_LIMIT_EXCEEDED' ? '网络费超过上限' : '暂仅支持报价'
        : walletConnectionState === 'disconnected'
          ? walletConnect.connecting ? '连接中…' : '连接钱包'
          : walletConnectionState === 'mismatch'
            ? '钱包账户不一致'
            : done
              ? '链上已确认'
              : preparing
                ? '准备中…'
                : signing
                  ? walletSigned ? '确认中…' : '等待钱包…'
                  : preparedOrder && !preparedOrderExpired
                    ? `唤起 ${signingWalletName} 签名`
                    : preparedOrderExpired || quoteExpired
                      ? '请先刷新报价'
                      : '准备交易'}
    </button>
  </div>);
}
