import { memo } from 'react';
import type { ChatController } from '../../hooks/useChatController';
import { useI18n } from '../../i18n/I18nContext';
import {
  getReplyRetryMessage,
  isRecoverableReply,
  isSupportedSwapIntent,
} from '../../lib/chatHistoryPolicy';
import { tradeCardInvalidationReason } from '../../lib/chatTradeLifecycle';
import { isUnresolvedSwapStatus } from '../../lib/swapRecovery';
import { AssetIdentity } from '../AssetIdentity';
import { ChatDepositCard } from '../ChatDepositCard';
import { ChatMemoryCard } from '../ChatMemoryCard';
import { ChatPortfolioCard } from '../ChatPortfolioCard';
import { ChatPriceAlertCard } from '../ChatPriceAlertCard';
import { ChatSwapReviewCard } from '../ChatSwapReviewCard';
import { ChatTradeStatusCard } from '../ChatTradeStatusCard';
import { AssistantMessageContent, ChatExecutionTrace } from './AssistantMessageContent';
import { messageRenderKey } from './messages';

export const ChatMessageList = memo(function ChatMessageList({ controller }: { controller: ChatController }) {
  const { pick } = useI18n();
  const {
    bumpHistoryRefresh,
    bumpPortfolioRefresh,
    depositAddress,
    editedSwapDrafts,
    effectiveTradeStatus,
    empty,
    handleInlineAction,
    historyLoading,
    loadPostSwapFollowUp,
    loading,
    messages,
    navigate,
    requestHistorySwapQuote,
    retryAssistantReply,
    sessionId,
    setDepositOpen,
    setMessages,
    statusCardIndexes,
    submitMessage,
    swapCardRefs,
    unresolvedTrade,
    updateTradeStatus,
  } = controller;
  return (
    <>
      {!empty &&
        messages.map((m, i) =>
          m.role === 'assistant' && m.trade_status && !statusCardIndexes.has(i)
            && !m.swap_intent && !m.portfolio_card && !m.price_alert_draft && !m.trade_draft ? null : (
            <div key={messageRenderKey(m, i)} className={`message-row ${m.role}`}>
              {m.role === 'assistant' && (
                <div className="message-avatar" aria-hidden>
                  ◉
                </div>
              )}
              <div
                className={`message-bubble ${m.role}${
                  m.role === 'assistant' && m.content.trim().length >= 320 ? ' is-detailed-answer' : ''
                }`}
              >
                {m.role === 'assistant' && m.executionSteps?.trim() ? (
                  <ChatExecutionTrace
                    text={m.executionSteps.trim()}
                    durationMs={m.thinkingDurationMs}
                  />
                ) : null}
                <div className="message-content">
                  {m.role === 'assistant' ? (
                    m.trade_status && !m.swap_intent && !m.portfolio_card ? null : (
                      <AssistantMessageContent
                        content={m.content}
                        fallbackActions={
                          !m.isHistory && isSupportedSwapIntent(m.swap_intent) && m.swap_intent.auto_preview
                            ? m.quick_actions?.filter(
                                (action) => !(action.kind === 'trade_control' && action.control === 'quote'),
                              )
                            : m.quick_actions
                        }
                        disabled={loading || historyLoading}
                        onAction={(action) => handleInlineAction(action, i)}
                      >
                        {m.portfolio_card && (
                          <ChatPortfolioCard
                            value={m.portfolio_card}
                            isHistory={m.isHistory}
                            disabled={loading || historyLoading || Boolean(unresolvedTrade)}
                            onDeposit={depositAddress ? () => setDepositOpen(true) : undefined}
                            onSell={(asset) => {
                              void submitMessage(
                                pick(
                                  `我想卖出 ${asset.symbol}，请先给我报价`,
                                  `I want to sell ${asset.symbol} — please show me a quote first`,
                                ),
                                [asset],
                              );
                            }}
                            onDetails={() => navigate('/portfolio')}
                          />
                        )}
                      </AssistantMessageContent>
                    )
                  ) : (
                    m.content
                  )}
                </div>
                {m.role === 'user' &&
                  m.selected_assets?.map((asset) => (
                    <AssetIdentity key={`${asset.symbol}:${asset.mint}`} symbol={asset.symbol} mint={asset.mint} />
                  ))}
                {m.role === 'assistant' && isRecoverableReply(m) && (
                  <button
                    type="button"
                    className="prompt-retry-button chat-reply-retry"
                    disabled={loading || historyLoading || getReplyRetryMessage(messages, i) === undefined}
                    onClick={() => retryAssistantReply(i)}
                    title={pick('重新发送这条回复对应的问题', 'Resend the prompt for this reply')}
                  >
                    {pick('重试', 'Retry')}
                  </button>
                )}
                {m.role === 'assistant' && m.memory_update && (
                  <ChatMemoryCard
                    value={m.memory_update}
                    sessionId={sessionId}
                    sourceMessageId={m.id}
                    disabled={loading}
                    onChange={(memoryUpdate) => {
                      setMessages((previous) => {
                        const next = [...previous];
                        const current = next[i];
                        if (!current) return previous;
                        next[i] = { ...current, memory_update: memoryUpdate };
                        return next;
                      });
                    }}
                  />
                )}
                {m.role === 'assistant' && m.deposit_card && (
                  <ChatDepositCard
                    address={m.deposit_card.address}
                    chainLabel={m.deposit_card.chain_label}
                    network={m.deposit_card.network}
                    onCheckAccount={() => navigate('/portfolio')}
                  />
                )}
                {m.role === 'assistant' && isSupportedSwapIntent(m.swap_intent) && (
                  <ChatSwapReviewCard
                    ref={(node) => {
                      const key = messageRenderKey(m, i);
                      if (node) swapCardRefs.current.set(key, node);
                      else swapCardRefs.current.delete(key);
                    }}
                    amount={m.swap_intent.amount}
                    inputSymbol={m.swap_intent.input_symbol}
                    outputSymbol={m.swap_intent.output_symbol}
                    inputMint={m.swap_intent.input_mint}
                    outputMint={m.swap_intent.output_mint}
                    slippageBps={m.swap_intent.slippage_bps}
                    tradeStatus={effectiveTradeStatus(m)}
                    invalidatedReason={
                      tradeCardInvalidationReason(messages, i) ??
                      (!isUnresolvedSwapStatus(effectiveTradeStatus(m)) && unresolvedTrade
                        ? pick(
                            '另一笔兑换仍在确认中，请先查询链上状态。',
                            'Another swap is still confirming — check its on-chain status first.',
                          )
                        : undefined)
                    }
                    onDraftChange={(draft) => {
                      editedSwapDrafts.current.set(messageRenderKey(m, i), draft);
                    }}
                    autoPreview={!m.isHistory && m.swap_intent.auto_preview}
                    readOnly={Boolean(m.isHistory)}
                    onRequestFreshQuote={m.isHistory ? () => requestHistorySwapQuote(i) : undefined}
                    freshQuoteDisabled={loading || historyLoading || Boolean(unresolvedTrade)}
                    sessionId={sessionId}
                    onRequestDeposit={() => setDepositOpen(true)}
                    onTradeStatus={(status) => {
                      updateTradeStatus(i, status);
                    }}
                    onSwapSuccess={(detail) => {
                      bumpPortfolioRefresh();
                      bumpHistoryRefresh();
                      void loadPostSwapFollowUp({ requestId: detail.requestId });
                    }}
                  />
                )}
                {m.role === 'assistant' && m.price_alert_draft && (
                  <ChatPriceAlertCard draft={m.price_alert_draft} />
                )}
                {m.role === 'assistant' && m.trade_status && statusCardIndexes.has(i) && (
                  <ChatTradeStatusCard
                    status={effectiveTradeStatus(m)!}
                    sessionId={sessionId}
                    autoRecover={Boolean(m.isHistory)}
                    onStatusChange={(status) => updateTradeStatus(i, status)}
                    onRecoveredSuccess={(status) => {
                      bumpPortfolioRefresh();
                      bumpHistoryRefresh();
                      if (status.request_id) void loadPostSwapFollowUp({ requestId: status.request_id });
                    }}
                  />
                )}
              </div>
            </div>
          ),
        )}
    </>
  );
}, (prev, next) => (
  prev.controller.empty === next.controller.empty
  && prev.controller.messages === next.controller.messages
  && prev.controller.loading === next.controller.loading
  && prev.controller.historyLoading === next.controller.historyLoading
  && prev.controller.sessionId === next.controller.sessionId
  && prev.controller.statusCardIndexes === next.controller.statusCardIndexes
  && prev.controller.unresolvedTrade === next.controller.unresolvedTrade
  && prev.controller.depositAddress === next.controller.depositAddress
));
