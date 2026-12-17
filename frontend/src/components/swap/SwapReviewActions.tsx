import type { SwapController } from '../../hooks/useSwapController';
import { useI18n } from '../../i18n/I18nContext';
import { swapQuoteRefreshLabel } from '../../lib/swapErrorPolicy';

export function SwapReviewActions({ controller }: { controller: SwapController }) {
  const { locale, pick } = useI18n();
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
    severeSwapRisk,
    signPreparedSwap,
    signing,
    signingWalletName,
    submissionBlockCode,
    submissionNotice,
    walletConnect,
    walletConnectionState,
    walletSigned,
  } = controller;
  const showDangerCta =
    severeSwapRisk && !submissionBlockCode && !done && walletConnectionState === 'connected';
  return (
    <div className="chat-swap-review-actions">
      <button
        type="button"
        className="chat-swap-review-btn secondary"
        disabled={interactionBlocked || loading || confirming || done}
        onClick={() => void loadPreview()}
      >
        {loading
          ? pick('检查中…', 'Checking…')
          : locale === 'en'
            ? 'Refresh Quote'
            : swapQuoteRefreshLabel(submissionBlockCode, preview?.submission?.details, '刷新报价')}
      </button>
      <button
        type="button"
        className={`chat-swap-review-btn${showDangerCta ? ' is-danger' : ''}`}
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
          submissionNotice ||
          (walletConnectionState === 'disconnected'
            ? pick('先连接与登录账户一致的 Solana 钱包', 'Connect the signed-in Solana wallet first')
            : walletConnectionState === 'mismatch'
              ? pick('当前钱包与登录账户不一致，不能交易', 'Wallet does not match signed-in account')
              : preparedOrder && !preparedOrderExpired
                ? pick(
                    `由当前点击直接唤起 ${signingWalletName} 签名`,
                    `Open ${signingWalletName} to sign directly`,
                  )
                : quoteExpired || preparedOrderExpired
                  ? pick('当前报价已失效，请先刷新报价', 'Quote expired — refresh first')
                  : pick('根据当前报价准备新的 Jupiter 待签名交易', 'Prepare a fresh Jupiter transaction from this quote'))
        }
      >
        {submissionBlockCode
          ? submissionBlockCode === 'TRANSACTION_ROUTE_UNSUPPORTED'
            ? pick('当前路线不可交易', 'Route unsupported')
            : submissionBlockCode === 'NETWORK_FEE_LIMIT_EXCEEDED'
              ? pick('网络费超过上限', 'Fee exceeds cap')
              : pick('暂仅支持报价', 'Quote Only')
          : walletConnectionState === 'disconnected'
            ? walletConnect.connecting
              ? pick('连接中…', 'Connecting…')
              : pick('连接钱包', 'Connect Wallet')
            : walletConnectionState === 'mismatch'
              ? pick('钱包账户不一致', 'Account Mismatch')
              : done
                ? pick('链上已确认', 'Confirmed')
                : preparing
                  ? pick('准备中…', 'Preparing…')
                  : signing
                    ? walletSigned
                      ? pick('确认中…', 'Confirming…')
                      : pick('等待钱包…', 'Waiting for Wallet…')
                    : preparedOrder && !preparedOrderExpired
                      ? pick(`唤起 ${signingWalletName} 签名`, `Sign with ${signingWalletName}`)
                      : preparedOrderExpired || quoteExpired
                        ? pick('请先刷新报价', 'Refresh Quote First')
                        : pick('准备交易', 'Prepare Swap')}
      </button>
    </div>
  );
}
