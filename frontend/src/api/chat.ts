import { apiPost, apiPostNdjson } from './client';
import type { MemoryUpdatePayload } from './memory';
import type { PriceAlertDraft } from './alerts';
import type { EngineEvent } from '../lib/engineEvents';
import type { ChatSelectedAsset } from '../lib/chatAssets';
import type {
  ChatSelectedAssetPayload,
  ChatTurnRequest,
  ChatTurnResponse as GeneratedChatTurnResponse,
  PostSwapSuggestionsRequest,
  TradeStatusRequest,
} from '../types/api.generated';

export interface ChatQuickAction {
  id: string;
  label: string;
  description?: string;
  kind?: 'navigate' | 'message' | 'deposit' | 'trade_control';
  target?: string;
  control?: 'quote' | 'confirm';
  message?: string;
  selected_assets?: ChatSelectedAsset[];
}

export interface ChatDepositCardPayload {
  address: string;
  chain_label: string;
  network: string;
}

/** A wallet-bound view; amounts always come from the authenticated portfolio API. */
export interface ChatPortfolioCardPayload {
  owner_id: string;
  chain: 'solana';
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
  /** Client-selected slippage when continuing a saved draft; never an old quote. */
  slippage_bps?: number;
}

export interface ChatTradeDraftPayload {
  state: 'proposed' | 'collecting' | 'cancelled';
  intent?: ChatSwapIntentPayload | null;
  source?: string;
}

/** Phase 1.5：会话内兑换状态 */
export type ChatTradeStatusKind = 'pending' | 'success' | 'failed';

export interface ChatTradeStatusPayload {
  status: ChatTradeStatusKind;
  stage?: 'quote' | 'prepare' | 'sign' | 'submit' | 'confirm' | 'reconcile' | 'unknown';
  action?: string;
  input_symbol?: string;
  output_symbol?: string;
  amount?: string;
  signature?: string | null;
  explorer_url?: string | null;
  error_code?: string | null;
  /** Fixed display copy only; clients never upload this field to the server. */
  error?: string | null;
  request_id?: string | null;
  /** Server intent timestamp, for pending feedback after restoring history. */
  started_at?: string | null;
}

/** Transport state for a completed answer or a recoverable generation failure. */
export interface ChatReplyState {
  reply_state?: 'complete' | 'recoverable_error';
  error_code?: string | null;
  retryable?: boolean;
}

export interface TradingChatResponse
  extends Partial<
      Omit<
        GeneratedChatTurnResponse,
        | 'ok'
        | 'user_id'
        | 'quick_actions'
        | 'portfolio_card'
        | 'deposit_card'
        | 'swap_intent'
        | 'trade_draft'
        | 'price_alert_draft'
        | 'execution_events'
        | 'memory_update'
        | 'context_usage'
        | 'reply_state'
        | 'error_code'
        | 'retryable'
        | 'actions_source'
        | 'actions_model'
        | 'actions_reason'
      >
    >,
    ChatReplyState {
  ok: boolean;
  user_id?: string;
  quick_actions?: ChatQuickAction[];
  portfolio_card?: ChatPortfolioCardPayload | null;
  deposit_card?: ChatDepositCardPayload | null;
  swap_intent?: ChatSwapIntentPayload | null;
  trade_draft?: ChatTradeDraftPayload | null;
  price_alert_draft?: PriceAlertDraft | null;
  /** 兼容旧响应；界面只展示脱敏后的 analysis_steps，不展示模型私有推理。 */
  thinking?: string | null;
  execution_events?: EngineEvent[];
  memory_update?: MemoryUpdatePayload | null;
  actions_source?: string;
  actions_model?: string | null;
  actions_reason?: string;
  context_usage?: {
    budget?: Record<string, number>;
    total_messages?: number;
    recent_messages?: number;
    summarized_messages?: number;
    recalled_memories?: number;
    recalled_events?: number;
  };
  error?: string;
  requestId?: string;
}

export type TradingChatStreamEvent =
  | { type: 'status'; message: string }
  | { type: 'engine_event'; event: EngineEvent }
  | { type: 'intent'; intent: Record<string, unknown> }
  | { type: 'answer_delta'; delta: string }
  | { type: 'answer_replace'; content: string }
  | { type: 'answer_complete'; response: TradingChatResponse }
  | {
      type: 'actions_ready';
      message_id?: number | null;
      quick_actions: ChatQuickAction[];
      actions_source?: string;
      actions_model?: string | null;
      actions_reason?: string;
    }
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
  selectedAssets?: ChatSelectedAsset[],
): Promise<TradingChatResponse> {
  const payload: ChatTurnRequest = {
    message,
    ...(selectedAssets?.length && { selected_assets: selectedAssets as ChatSelectedAssetPayload[] }),
    ...(userId && { user_id: userId }),
    ...(sessionId && { session_id: sessionId }),
  };
  return apiPost<TradingChatResponse>(
    '/trading/chat',
    payload,
    userId ? { 'x-user-id': userId } : undefined,
  );
}

export async function postTradingChatStream(
  message: string,
  userId: string,
  sessionId: string | undefined,
  onEvent: (event: TradingChatStreamEvent) => void,
  signal?: AbortSignal,
  selectedAssets?: ChatSelectedAsset[],
): Promise<TradingChatResponse> {
  let result: TradingChatResponse | undefined;
  const payload: ChatTurnRequest = {
    message,
    user_id: userId,
    ...(selectedAssets?.length && { selected_assets: selectedAssets as ChatSelectedAssetPayload[] }),
    ...(sessionId && { session_id: sessionId }),
  };
  await apiPostNdjson<TradingChatStreamEvent>(
    '/trading/chat/stream',
    payload,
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
  errorCode?: string;
  stage?: ChatTradeStatusPayload['stage'];
  requestId?: string;
  userId?: string;
}): Promise<TradeStatusResponse> {
  const payload: TradeStatusRequest & { signature?: string } = {
    session_id: params.sessionId,
    status: params.status,
    ...(params.amount && { amount: params.amount }),
    ...(params.inputSymbol && { input_symbol: params.inputSymbol }),
    ...(params.outputSymbol && { output_symbol: params.outputSymbol }),
    ...(params.signature && { signature: params.signature }),
    ...(params.errorCode && { error_code: params.errorCode }),
    ...(params.stage && { stage: params.stage }),
    ...(params.requestId && { request_id: params.requestId }),
  };
  return apiPost<TradeStatusResponse>(
    '/trading/chat/trade-status',
    payload,
    params.userId ? { 'x-user-id': params.userId } : undefined,
  );
}

export interface PostSwapSuggestionsResponse {
  ok: boolean;
  assistant_message_id?: number;
  session_id?: string | null;
  reply?: string;
  suggestions?: ChatQuickAction[];
  source?: string;
  error?: string;
}

/** 仅凭服务端确认的 request_id 生成成交后的建议。 */
export function postSwapSuggestions(params: {
  sessionId: string;
  requestId: string;
  userId?: string;
}): Promise<PostSwapSuggestionsResponse> {
  const payload: PostSwapSuggestionsRequest = {
    session_id: params.sessionId,
    request_id: params.requestId,
  };
  return apiPost<PostSwapSuggestionsResponse>(
    '/trading/chat/post-swap-suggestions',
    payload,
    params.userId ? { 'x-user-id': params.userId } : undefined,
    { timeoutMs: 15_000 },
  );
}
