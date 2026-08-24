import { apiPost, apiPostNdjson } from './client';
import type { MemoryUpdatePayload } from './memory';
import type { PriceAlertDraft } from './alerts';

export interface ChatQuickAction {
  id: string;
  label: string;
  kind?: 'navigate' | 'message' | 'deposit';
  target?: string;
  message?: string;
}

export interface ChatDepositCardPayload {
  address: string;
  chain_label: string;
  network: string;
}

/** 后端解析的任意精确 mint ExactIn 兑换意图（不直接执行） */
export interface ChatSwapIntentPayload {
  action: 'swap';
  input_symbol: string;
  output_symbol: string;
  input_mint?: string;
  output_mint?: string;
  amount: string;
  mode?: string;
  /** 查看报价/确认等确定性控制指令会要求卡片直接加载最新预览。 */
  auto_preview?: boolean;
}

/** Phase 1.5：会话内兑换状态 */
export type ChatTradeStatusKind = 'pending' | 'success' | 'failed';

export interface ChatTradeStatusPayload {
  status: ChatTradeStatusKind;
  action?: string;
  input_symbol?: string;
  output_symbol?: string;
  amount?: string;
  signature?: string | null;
  explorer_url?: string | null;
  error?: string | null;
}

export interface TradingChatResponse {
  ok: boolean;
  reply?: string;
  user_id?: string;
  session_id?: string;
  quick_actions?: ChatQuickAction[];
  deposit_card?: ChatDepositCardPayload | null;
  swap_intent?: ChatSwapIntentPayload | null;
  price_alert_draft?: PriceAlertDraft | null;
  /** 兼容旧响应；界面只展示脱敏后的 analysis_steps，不展示模型私有推理。 */
  thinking?: string | null;
  analysis_steps?: string[];
  stream_mode?: 'provider_native' | 'compatibility_fallback' | 'non_stream';
  memory_update?: MemoryUpdatePayload | null;
  assistant_message_id?: number | null;
  context_usage?: {
    budget?: Record<string, number>;
    total_messages?: number;
    recent_messages?: number;
    summarized_messages?: number;
    recalled_memories?: number;
    recalled_events?: number;
  };
  error?: string;
}

export type TradingChatStreamEvent =
  | { type: 'status'; message: string }
  | { type: 'intent'; intent: Record<string, unknown> }
  | { type: 'answer_delta'; delta: string }
  | { type: 'done'; response: TradingChatResponse }
  | { type: 'error'; error: string };

export interface TradeStatusResponse {
  ok: boolean;
  session_id?: string;
  trade_status?: ChatTradeStatusPayload;
  reply?: string;
  error?: string;
}

export function postTradingChat(
  message: string,
  userId?: string,
  sessionId?: string,
): Promise<TradingChatResponse> {
  return apiPost<TradingChatResponse>(
    '/trading/chat',
    {
      message,
      ...(userId && { user_id: userId }),
      ...(sessionId && { session_id: sessionId }),
    },
    userId ? { 'x-user-id': userId } : undefined,
  );
}

export async function postTradingChatStream(
  message: string,
  userId: string,
  sessionId: string | undefined,
  onEvent: (event: TradingChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<TradingChatResponse> {
  let result: TradingChatResponse | undefined;
  await apiPostNdjson<TradingChatStreamEvent>(
    '/trading/chat/stream',
    {
      message,
      user_id: userId,
      ...(sessionId && { session_id: sessionId }),
    },
    (event) => {
      onEvent(event);
      if (event.type === 'done') result = event.response;
      if (event.type === 'error') throw new Error(event.error);
    },
    { extraHeaders: { 'x-user-id': userId }, signal },
  );
  if (!result) throw new Error('聊天流已结束，但没有最终结果');
  return result;
}

export function postTradeStatus(params: {
  sessionId: string;
  status: ChatTradeStatusKind;
  amount?: string;
  inputSymbol?: string;
  outputSymbol?: string;
  signature?: string;
  error?: string;
  userId?: string;
}): Promise<TradeStatusResponse> {
  return apiPost<TradeStatusResponse>(
    '/trading/chat/trade-status',
    {
      session_id: params.sessionId,
      status: params.status,
      ...(params.amount && { amount: params.amount }),
      ...(params.inputSymbol && { input_symbol: params.inputSymbol }),
      ...(params.outputSymbol && { output_symbol: params.outputSymbol }),
      ...(params.signature && { signature: params.signature }),
      ...(params.error && { error: params.error }),
    },
    params.userId ? { 'x-user-id': params.userId } : undefined,
  );
}

export interface PostSwapSuggestionsResponse {
  ok: boolean;
  session_id?: string | null;
  reply?: string;
  suggestions?: ChatQuickAction[];
  source?: string;
  error?: string;
}

/** 兑换成功后：LLM/规则生成下一步推荐，并可选写入会话 */
export function postSwapSuggestions(params: {
  sessionId?: string;
  amount: string;
  inputSymbol: string;
  outputSymbol: string;
  outputAmount?: string;
  signature?: string;
  userId?: string;
}): Promise<PostSwapSuggestionsResponse> {
  return apiPost<PostSwapSuggestionsResponse>(
    '/trading/chat/post-swap-suggestions',
    {
      ...(params.sessionId && { session_id: params.sessionId }),
      amount: params.amount,
      input_symbol: params.inputSymbol,
      output_symbol: params.outputSymbol,
      ...(params.outputAmount && { output_amount: params.outputAmount }),
      ...(params.signature && { signature: params.signature }),
    },
    params.userId ? { 'x-user-id': params.userId } : undefined,
  );
}
