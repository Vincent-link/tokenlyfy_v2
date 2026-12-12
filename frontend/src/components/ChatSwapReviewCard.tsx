import { forwardRef, useImperativeHandle } from 'react';
import { useSwapController } from '../hooks/useSwapController';
import { AssetIdentity } from './AssetIdentity';
import { SwapAmountField } from './swap/SwapAmountField';
import { SwapReviewBody } from './swap/SwapReviewBody';
import type { ChatSwapReviewCardHandle, SwapReviewProps } from './swap/types';
export type { ChatSwapReviewCardHandle } from './swap/types';

/** Conversation view; the controller owns quote and signing state. */
export const ChatSwapReviewCard = forwardRef<ChatSwapReviewCardHandle, SwapReviewProps>(function ChatSwapReviewCard(props, ref) {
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
      <div className="chat-swap-review-title">兑换预览</div>
      {!readOnly && (
        <p className="chat-swap-review-hint subtle small" aria-label="兑换步骤">
          报价 → 核对 → 钱包确认 → 结果<br />
          当前：{invalidatedReason ? '草稿已停用' : pendingConfirmation ? '结果待确认'
            : done ? '链上已确认' : signing ? walletSigned ? '正在确认链上结果' : '等待钱包确认'
              : preparing ? '准备最新交易' : loading ? '获取报价并预检'
                : error ? '请处理下方提示' : preparedOrder ? '核对待签名交易' : preview ? '核对报价' : '等待报价'}
        </p>
      )}
      <p className="chat-swap-review-summary">
        {draft.amount || '—'} {inputSymbol} → {outputSymbol}
      </p>
      {invalidatedReason && <p className="chat-swap-review-hint subtle small" role="status">{invalidatedReason}</p>}
      {pendingConfirmation && (
        <p className="chat-swap-review-warn" role="status">原交易仍在确认中，请在交易状态卡查询结果；确认前不能重新提交。</p>
      )}
      <div className="chat-swap-asset-identities">
        {(inputMint || input?.mint) && <AssetIdentity label="支付资产" symbol={inputSymbol} mint={inputMint || input!.mint} />}
        {(outputMint || output?.mint) && <AssetIdentity label="接收资产" symbol={outputSymbol} mint={outputMint || output!.mint} />}
      </div>
      <p
        className={`chat-swap-review-hint small ${submissionNotice ? 'chat-swap-review-warn' : 'subtle'}`}
        role={submissionNotice ? 'status' : undefined}
      >
        {readOnly
          ? '这是历史交易草稿。重新获取报价后，会按当前余额和市场价格生成新的报价卡片。'
          : submissionNotice || '在对话内核对报价与滑点后，先准备最新交易，再由你点击唤起当前钱包签名。网络费由钱包支付，平台费以预览为准；Agent 无法绕过你的签名。'}
      </p>

      {readOnly && (
        <button
          type="button"
          className="chat-swap-review-btn"
          disabled={freshQuoteDisabled || !onRequestFreshQuote || Boolean(invalidatedReason) || pendingConfirmation}
          onClick={showLatestQuote}
        >
          重新获取报价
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
          {loading || tokenLoading ? '准备报价…' : '查看报价'}
        </button>
      )}

      <SwapReviewBody controller={controller} />
    </div>
  );
});
