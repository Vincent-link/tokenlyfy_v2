import { forwardRef, useImperativeHandle } from 'react';
import { useSwapController } from '../hooks/useSwapController';
import { useI18n } from '../i18n/I18nContext';
import { AssetIdentity } from './AssetIdentity';
import { SwapAmountField } from './swap/SwapAmountField';
import { SwapReviewBody } from './swap/SwapReviewBody';
import type { ChatSwapReviewCardHandle, SwapReviewProps } from './swap/types';
export type { ChatSwapReviewCardHandle } from './swap/types';

/** Conversation view; the controller owns quote and signing state. */
export const ChatSwapReviewCard = forwardRef<ChatSwapReviewCardHandle, SwapReviewProps>(function ChatSwapReviewCard(props, ref) {
  const { pick } = useI18n();
  const controller = useSwapController(props);
  const {
    attention,
    done,
    draft,
    error,
    expanded,
    freshQuoteDisabled,
    input,
    inputMint,
    inputSymbol,
    interactionBlocked,
    invalidatedReason,
    loadPreview,
    loading,
    onRequestFreshQuote,
    output,
    outputMint,
    outputSymbol,
    pendingConfirmation,
    preparedOrder,
    preparing,
    preview,
    readOnly,
    rootRef,
    showLatestQuote,
    signing,
    submissionNotice,
    tokenLoading,
    walletSigned,
  } = controller;
  useImperativeHandle(ref, () => ({
    showQuote: showLatestQuote,
    // Follow-up actions only fetch quotes; signing requires the review button.
    revealForConfirmation: showLatestQuote,
  }));
  return (
    <div
      ref={rootRef}
      className={`chat-swap-review-card${attention ? ' attention' : ''}`}
    >
      <div className="chat-swap-review-title">{pick('兑换预览', 'Swap Preview')}</div>
      {!readOnly && (
        <p className="chat-swap-review-hint subtle small" aria-label={pick('兑换步骤', 'Swap steps')}>
          {pick('报价 → 核对 → 钱包确认 → 结果', 'Quote → Review → Sign → Result')}
          <br />
          {pick('当前：', 'Step: ')}
          {invalidatedReason
            ? pick('草稿已停用', 'Draft inactive')
            : pendingConfirmation
              ? pick('结果待确认', 'Awaiting confirmation')
              : done
                ? pick('链上已确认', 'Confirmed on-chain')
                : signing
                  ? walletSigned
                    ? pick('正在确认链上结果', 'Confirming on-chain')
                    : pick('等待钱包确认', 'Waiting for wallet signature')
                  : preparing
                    ? pick('准备最新交易', 'Preparing transaction')
                    : loading
                      ? pick('获取报价并预检', 'Fetching quote & checks')
                      : error
                        ? pick('请处理下方提示', 'Action required below')
                        : preparedOrder
                          ? pick('核对待签名交易', 'Review unsigned transaction')
                          : preview
                            ? pick('核对报价', 'Review quote')
                            : pick('等待报价', 'Ready to quote')}
        </p>
      )}
      <p className="chat-swap-review-summary">
        {draft.amount || '—'} {inputSymbol} → {outputSymbol}
      </p>
      {invalidatedReason && <p className="chat-swap-review-hint subtle small" role="status">{invalidatedReason}</p>}
      {pendingConfirmation && (
        <p className="chat-swap-review-warn" role="status">
          {pick(
            '原交易仍在确认中，请在交易状态卡查询结果；确认前不能重新提交。',
            'Original transaction is still confirming — check the status card first and do not resubmit.',
          )}
        </p>
      )}
      <div className="chat-swap-asset-identities">
        {(inputMint || input?.mint) && (
          <AssetIdentity label={pick('支付资产', 'Pay')} symbol={inputSymbol} mint={inputMint || input!.mint} />
        )}
        {(outputMint || output?.mint) && (
          <AssetIdentity label={pick('接收资产', 'Receive')} symbol={outputSymbol} mint={outputMint || output!.mint} />
        )}
      </div>
      <p
        className={`chat-swap-review-hint small ${submissionNotice ? 'chat-swap-review-warn' : 'subtle'}`}
        role={submissionNotice ? 'status' : undefined}
      >
        {readOnly
          ? pick(
              '这是历史交易草稿。重新获取报价后，会按当前余额和市场价格生成新的报价卡片。',
              'Historical swap draft. Request a fresh quote to generate a new card using live balances and prices.',
            )
          : submissionNotice ||
            pick(
              '在对话内核对报价与滑点后，先准备最新交易，再由你点击唤起当前钱包签名。网络费由钱包支付，平台费以预览为准；Agent 无法绕过你的签名。',
              'Review quote and slippage here, prepare the latest transaction, then sign explicitly in your wallet. Network fees are paid by your wallet; the assistant can never bypass your signature.',
            )}
      </p>

      {readOnly && (
        <button
          type="button"
          className="chat-swap-review-btn"
          disabled={freshQuoteDisabled || !onRequestFreshQuote || Boolean(invalidatedReason) || pendingConfirmation}
          onClick={showLatestQuote}
        >
          {pick('重新获取报价', 'Get Fresh Quote')}
        </button>
      )}

      <SwapAmountField controller={controller} />

      {!readOnly && !expanded && (
        <button
          type="button"
          className="chat-swap-review-btn"
          disabled={interactionBlocked || loading || tokenLoading}
          onClick={() => void loadPreview()}
        >
          {loading || tokenLoading ? pick('准备报价…', 'Preparing quote…') : pick('查看报价', 'Preview Quote')}
        </button>
      )}

      <SwapReviewBody controller={controller} />
    </div>
  );
});
