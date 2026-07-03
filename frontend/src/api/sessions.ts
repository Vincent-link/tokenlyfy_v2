import { apiGet } from './client';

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
  quick_actions?: { id: string; label: string }[];
  deposit_card?: {
    address: string;
    chain_label: string;
    network: string;
  } | null;
  tx_card?: {
    type: 'swap';
    chain_id: string;
    input_symbol: string;
    output_symbol: string;
    input_mint: string;
    output_mint: string;
    input_amount: string;
    input_decimals?: number;
    summary?: string;
    from_address?: string | null;
  } | null;
}

export interface ChatMessageRow {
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

export function getChatSessionDetail(userId: string, sessionId: string): Promise<ChatSessionDetailResponse> {
  return apiGet<ChatSessionDetailResponse>(
    `/chat/sessions/${encodeURIComponent(sessionId)}`,
    { user_id: userId },
    { 'x-user-id': userId },
  );
}
