import type { ChatSwapIntentPayload, ChatTradeDraftPayload, ChatTradeStatusPayload } from '../api/chat';

interface TradeMessage {
  role: string;
  swap_intent?: ChatSwapIntentPayload | null;
  trade_draft?: ChatTradeDraftPayload | null;
  trade_status?: ChatTradeStatusPayload | null;
}

/** Only explicit structured events affect a card; never interpret assistant prose. */
export function tradeCardInvalidationReason(messages: readonly TradeMessage[], index: number): string | undefined {
  if (!messages[index]?.swap_intent) return undefined;
  for (let i = messages.length - 1; i > index; i -= 1) {
    const message = messages[i];
    if (message.role !== 'assistant') continue;
    if (message.trade_draft?.state === 'cancelled') return '这笔兑换草稿已取消。';
    if (message.swap_intent || message.trade_draft?.state === 'proposed' || message.trade_draft?.state === 'collecting') {
      return '这笔草稿已被后续兑换请求替代，请使用最新的交易卡。';
    }
    if (message.trade_status?.status === 'success') return '本轮兑换已完成，请重新发起新的兑换请求。';
  }
  return undefined;
}

/** A request can have several history events; terminal evidence outranks old pending events. */
export function latestTradeStatuses(messages: readonly TradeMessage[]): Map<string, ChatTradeStatusPayload> {
  const result = new Map<string, ChatTradeStatusPayload>();
  for (const message of messages) {
    const status = message.trade_status;
    if (!status?.request_id) continue;
    const previous = result.get(status.request_id);
    result.set(status.request_id, mergeTradeStatus(previous, status));
  }
  return result;
}

/** Render/poll each request once even when old history contains repeated events. */
export function tradeStatusCardIndexes(messages: readonly TradeMessage[]): Set<number> {
  const indexes = new Set<number>();
  const seen = new Set<string>();
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.role !== 'assistant' || !message.trade_status) continue;
    const id = message.trade_status.request_id;
    if (id && seen.has(id)) continue;
    if (id) seen.add(id);
    indexes.add(index);
  }
  return indexes;
}

export function sameTradeStatus(a: ChatTradeStatusPayload, b: ChatTradeStatusPayload): boolean {
  return a.request_id === b.request_id && a.status === b.status && a.stage === b.stage
    && a.signature === b.signature && a.error_code === b.error_code;
}

export function mergeTradeStatus(previous: ChatTradeStatusPayload | undefined, incoming: ChatTradeStatusPayload): ChatTradeStatusPayload {
  if (previous?.request_id && previous.request_id === incoming.request_id
    && (previous.status === 'success' || (previous.status === 'failed' && !previous.error_code?.includes('UNKNOWN') && incoming.status === 'pending'))) return previous;
  return incoming;
}

export interface ContinuedSwapDraft { amount: string; slippageBps: number }

/** Keep fresh responses authoritative for asset identity; restore only the user's reviewed draft settings. */
export function withContinuedSwapDraft(
  fresh: ChatSwapIntentPayload | null | undefined,
  original: ChatSwapIntentPayload,
  draft: ContinuedSwapDraft,
): ChatSwapIntentPayload | null | undefined {
  if (!fresh || fresh.input_mint !== original.input_mint || fresh.output_mint !== original.output_mint
    || fresh.amount !== draft.amount || !Number.isInteger(draft.slippageBps) || draft.slippageBps < 1 || draft.slippageBps > 5000) return fresh;
  return { ...fresh, slippage_bps: draft.slippageBps };
}
