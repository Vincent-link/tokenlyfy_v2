import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { TradingContext, type TradingContextValue } from './TradingContext';
import { useWalletLinkSync } from '../hooks/useWalletLinkSync';
import {
  clearLegacyAuthStorage,
  clearStoredTradingSessionId,
  clearWeb3Auth,
  setStoredTradingUserId,
} from '../lib/tradingUserId';
import { getWalletAuthSession } from '../api/wallet';
import { postWalletAuthLogout } from '../api/wallet';

/** 全局交易/登录上下文（包裹路由，供 LoginPage 与 MainLayout 共用） */
export function TradingProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const [userId, setUserId] = useState<string | undefined>(undefined);
  const [authReady, setAuthReady] = useState(false);
  const [resumeSessionId, setResumeSessionId] = useState<string | undefined>();
  const [activeSessionId, setActiveSessionId] = useState<string | undefined>(undefined);
  const [historyRefreshTick, setHistoryRefreshTick] = useState(0);
  const [newChatTick, setNewChatTick] = useState(0);
  const [portfolioRefreshTick, setPortfolioRefreshTick] = useState(0);

  const bumpHistoryRefresh = useCallback(() => {
    setHistoryRefreshTick((n) => n + 1);
  }, []);

  const bumpPortfolioRefresh = useCallback(() => {
    setPortfolioRefreshTick((n) => n + 1);
  }, []);

  useEffect(() => {
    clearLegacyAuthStorage();
    getWalletAuthSession()
      .then((r) => {
        if (r.ok && r.user_id) {
          setStoredTradingUserId(r.user_id);
          setUserId(r.user_id);
        } else {
          clearWeb3Auth();
          setUserId(undefined);
        }
      })
      .catch(() => {
        clearWeb3Auth();
        setUserId(undefined);
      })
      .finally(() => setAuthReady(true));
  }, []);

  const handleLinked = useCallback((id: string) => {
    setStoredTradingUserId(id);
    setUserId(id);
  }, []);

  const handleClear = useCallback(() => {
    void postWalletAuthLogout().catch(() => undefined);
    clearWeb3Auth();
    clearStoredTradingSessionId();
    setUserId(undefined);
    setResumeSessionId(undefined);
    setActiveSessionId(undefined);
  }, []);

  const { syncNow } = useWalletLinkSync(handleClear);

  const resumeConsumed = useCallback(() => setResumeSessionId(undefined), []);

  const continueChatSession = useCallback(
    (sessionId: string) => {
      setActiveSessionId(sessionId);
      setResumeSessionId(sessionId);
      navigate('/chat');
    },
    [navigate],
  );

  const startNewChat = useCallback(() => {
    clearStoredTradingSessionId();
    setActiveSessionId(undefined);
    setResumeSessionId(undefined);
    setNewChatTick((n) => n + 1);
    navigate('/chat');
  }, [navigate]);

  const value = useMemo<TradingContextValue>(
    () => ({
      userId,
      authReady,
      isLoggedIn: Boolean(authReady && userId),
      activeSessionId,
      setActiveSessionId,
      historyRefreshTick,
      bumpHistoryRefresh,
      portfolioRefreshTick,
      bumpPortfolioRefresh,
      resumeSessionId,
      onResumeConsumed: resumeConsumed,
      continueChatSession,
      startNewChat,
      newChatTick,
      syncWalletNow: syncNow,
      onWeb3Login: handleLinked,
      logout: handleClear,
    }),
    [
      userId,
      authReady,
      activeSessionId,
      historyRefreshTick,
      bumpHistoryRefresh,
      portfolioRefreshTick,
      bumpPortfolioRefresh,
      resumeSessionId,
      resumeConsumed,
      continueChatSession,
      startNewChat,
      newChatTick,
      syncNow,
      handleLinked,
      handleClear,
    ],
  );

  return <TradingContext.Provider value={value}>{children}</TradingContext.Provider>;
}
