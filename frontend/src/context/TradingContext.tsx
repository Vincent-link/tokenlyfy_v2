import { createContext, useContext } from 'react';

export interface TradingContextValue {
  userId?: string;
  resumeSessionId?: string;
  onResumeConsumed: () => void;
  /** 从历史进入对话并恢复该 session */
  continueChatSession: (sessionId: string) => void;
  /** 与当前已连接钱包同步 POST /wallet/link */
  syncWalletNow: () => Promise<void>;
}

export const TradingContext = createContext<TradingContextValue | null>(null);

export function useTradingContext(): TradingContextValue {
  const v = useContext(TradingContext);
  if (!v) {
    throw new Error('useTradingContext must be used within TradingContext.Provider');
  }
  return v;
}
