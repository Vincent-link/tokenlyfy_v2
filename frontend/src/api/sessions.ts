import { apiGet } from './client';
import type { ChatPortfolioCardPayload, ChatQuickAction, ChatReplyState, ChatSwapIntentPayload, ChatTradeDraftPayload, ChatTradeStatusPayload } from './chat';
import type { MemoryUpdatePayload } from './memory';
import type { PriceAlertDraft } from './alerts';
import type { ChatSelectedAsset } from '../lib/chatAssets';
import type {
  ChatSessionDetailResponse as GeneratedChatSessionDetailResponse,
  ChatSessionListResponse as GeneratedChatSessionListResponse,
} from '../types/api.generated';

export interface ChatSessionRow {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ChatSessionsResponse extends Omit<GeneratedChatSessionListResponse, 'sessions'> {
  sessions: ChatSessionRow[];
}

/** 与后端 chat_messages.meta JSON 对齐 */
export interface ChatMessageMetaPayload extends ChatReplyState {
  selected_assets?: ChatSelectedAsset[];
  quick_actions?: ChatQuickAction[];
  portfolio_card?: ChatPortfolioCardPayload | null;
  deposit_card?: {
    address: string;
    chain_label: string;
    network: string;
  } | null;
  swap_intent?: ChatSwapIntentPayload | null;
  trade_draft?: ChatTradeDraftPayload | null;
  price_alert_draft?: PriceAlertDraft | null;
  trade_status?: ChatTradeStatusPayload | null;
  /** @deprecated 旧版内部推理字段。仅为兼容读取，前端禁止展示。 */
  thinking?: string | null;
  /** 可面向用户展示的脱敏执行摘要。 */
  analysis_steps?: string[];
  memory_update?: MemoryUpdatePayload | null;
}

export interface ChatMessageRow {
  id?: number;
  role: string;
  content: string;
  meta?: ChatMessageMetaPayload | null;
}

export interface ChatSessionDetailResponse extends Omit<GeneratedChatSessionDetailResponse, 'messages'> {
  messages: ChatMessageRow[];
}

export function getChatSessions(
  userId: string,
  limit = 50,
  signal?: AbortSignal,
): Promise<ChatSessionsResponse> {
  return apiGet<ChatSessionsResponse>(
    '/chat/sessions',
    { user_id: userId, limit },
    { 'x-user-id': userId },
    { signal },
  );
}

export function getChatSessionDetail(
  userId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<ChatSessionDetailResponse> {
  return apiGet<ChatSessionDetailResponse>(
    `/chat/sessions/${encodeURIComponent(sessionId)}`,
    { user_id: userId },
    { 'x-user-id': userId },
    { signal },
  );
}
