import { createContext, useContext } from 'react';

export interface AuthContextValue {
  userId?: string;
  /** 会话校验是否完成（避免闪烁） */
  authReady: boolean;
  /** 服务暂时不可用时保留会话，校验成功前不开放受保护操作。 */
  authError?: string;
  retryAuth: () => Promise<void>;
  /** 已完成 Web3 签名登录（非仅钱包连接） */
  isLoggedIn: boolean;
  /** 闲置锁定或登录过期后的用户提示 */
  authNotice?: string;
  clearAuthNotice: () => void;
  /** 重新同步链上资产（需已 Web3 登录） */
  syncWalletNow: () => Promise<void>;
  /** 签名登录成功后回调 */
  onWeb3Login?: (userId: string) => void;
  /** 清除本地登录态 */
  logout: () => void;
}

export interface RefreshSignalsValue {
  /** 递增后刷新侧栏历史列表 */
  historyRefreshTick: number;
  bumpHistoryRefresh: () => void;
  /** 递增后使 Portfolio 重新拉取（如 swap 成功后） */
  portfolioRefreshTick: number;
  bumpPortfolioRefresh: () => void;
  /** 递增后 Chat 清空本地消息（配合 startNewChat） */
  newChatTick: number;
}

export interface SessionNavValue {
  /** 当前聊天页激活的 session_id（侧栏高亮） */
  activeSessionId?: string;
  setActiveSessionId: (sessionId: string | undefined) => void;
  resumeSessionId?: string;
  onResumeConsumed: () => void;
  /** 从历史进入对话并恢复该 session */
  continueChatSession: (sessionId: string) => void;
  /** 侧栏「新对话」：清空当前会话并回到聊天页 */
  startNewChat: () => void;
}

export interface TradingContextValue
  extends AuthContextValue,
    RefreshSignalsValue,
    SessionNavValue {}

export const AuthContext = createContext<AuthContextValue | null>(null);
export const RefreshSignalsContext = createContext<RefreshSignalsValue | null>(null);
export const SessionNavContext = createContext<SessionNavValue | null>(null);
export const TradingContext = createContext<TradingContextValue | null>(null);

export function useAuthContext(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error('useAuthContext must be used within AuthContext.Provider');
  }
  return value;
}

export function useRefreshSignals(): RefreshSignalsValue {
  const value = useContext(RefreshSignalsContext);
  if (!value) {
    throw new Error('useRefreshSignals must be used within RefreshSignalsContext.Provider');
  }
  return value;
}

export function useSessionNav(): SessionNavValue {
  const value = useContext(SessionNavContext);
  if (!value) {
    throw new Error('useSessionNav must be used within SessionNavContext.Provider');
  }
  return value;
}

export function useTradingContext(): TradingContextValue {
  const v = useContext(TradingContext);
  if (!v) {
    throw new Error('useTradingContext must be used within TradingContext.Provider');
  }
  return v;
}
