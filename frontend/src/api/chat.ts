import { apiPost } from './client';

export interface ChatQuickAction {
  id: string;
  label: string;
}

export interface ChatDepositCardPayload {
  address: string;
  chain_label: string;
  network: string;
  cluster?: string;
}

export interface ChatTxCardPayload {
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
}

export interface TradingChatResponse {
  ok: boolean;
  reply?: string;
  user_id?: string;
  session_id?: string;
  quick_actions?: ChatQuickAction[];
  deposit_card?: ChatDepositCardPayload | null;
  tx_card?: ChatTxCardPayload | null;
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
