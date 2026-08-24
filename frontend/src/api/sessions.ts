import { apiGet } from './client';
import type { ChatQuickAction } from './chat';
import type { MemoryUpdatePayload } from './memory';
import type { PriceAlertDraft } from './alerts';

export interface ChatSessionRow {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ChatSessionsResponse {
  ok: boolean;
  user_id: string;
  sessions: ChatSessionRow[];
}

/** 与后端 chat_messages.meta JSON 对齐 */
export interface ChatMessageMetaPayload {
  quick_actions?: ChatQuickAction[];
  deposit_card?: {
    address: string;
    chain_label: string;
    network: string;
  } | null;
  swap_intent?: {
    action: 'swap';
    input_symbol: string;
    output_symbol: string;
    input_mint?: string;
    output_mint?: string;
    amount: string;
    mode?: string;
    auto_preview?: boolean;
  } | null;
  price_alert_draft?: PriceAlertDraft | null;
  trade_status?: {
    status: 'pending' | 'success' | 'failed';
    action?: string;
    input_symbol?: string;
    output_symbol?: string;
    amount?: string;
    signature?: string | null;
    explorer_url?: string | null;
    error?: string | null;
  } | null;
  /** 模型推理过程（reasoning_content），历史回放用 */
  thinking?: string | null;
  analysis_steps?: string[];
  memory_update?: MemoryUpdatePayload | null;
}

export interface ChatMessageRow {
  id?: number;
  role: string;
  content: string;
  meta?: ChatMessageMetaPayload | null;
}

export interface ChatSessionDetailResponse {
  ok: boolean;
  session_id: string;
  user_id: string;
  messages: ChatMessageRow[];
}

export function getChatSessions(userId: string, limit = 50): Promise<ChatSessionsResponse> {
  return apiGet<ChatSessionsResponse>(
    '/chat/sessions',
    { user_id: userId, limit },
    { 'x-user-id': userId },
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
