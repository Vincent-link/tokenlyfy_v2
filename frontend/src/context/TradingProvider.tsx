import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  AuthContext,
  RefreshSignalsContext,
  SessionNavContext,
  TradingContext,
  type AuthContextValue,
  type RefreshSignalsValue,
  type SessionNavValue,
  type TradingContextValue,
} from './TradingContext';
import { useWalletLinkSync } from '../hooks/useWalletLinkSync';
import {
  clearLegacyAuthStorage,
  clearStoredTradingSessionId,
  clearWeb3Auth,
  setStoredTradingUserId,
} from '../lib/tradingUserId';
import { getWalletAuthSession, postWalletAuthLogout } from '../api/wallet';
import { ApiError } from '../api/client';
import {
  AUTH_LAST_ACTIVITY_KEY,
  AUTH_SESSION_INVALIDATED_EVENT,
  AUTH_SESSION_SYNC_KEY,
  DEFAULT_WARNING_WINDOW_MS,
  evaluateSessionDeadline,
  resolveIdleTimeoutMs,
  type SessionDeadlineSource,
} from '../lib/authSessionPolicy';

const IDLE_TIMEOUT_MS = resolveIdleTimeoutMs(import.meta.env.VITE_AUTH_IDLE_TIMEOUT_MINUTES);
const SESSION_CHECK_INTERVAL_MS = 15_000;
const ACTIVITY_WRITE_INTERVAL_MS = 15_000;
const SERVER_SESSION_TOUCH_INTERVAL_MS = 5 * 60_000;
const SERVER_SESSION_ACTIVE_WINDOW_MS = 5 * 60_000;

interface SessionWarning {
  source: SessionDeadlineSource;
  remainingMs: number;
}

interface SessionSyncMessage {
  type: 'login' | 'logout';
  at: number;
  source: string;
  reason?: string;
}

function readLastActivity(): number | undefined {
  try {
    const value = Number(localStorage.getItem(AUTH_LAST_ACTIVITY_KEY));
    return Number.isFinite(value) && value > 0 ? value : undefined;
  } catch {
    return undefined;
  }
}

function writeLastActivity(at: number): void {
  try {
    localStorage.setItem(AUTH_LAST_ACTIVITY_KEY, String(at));
  } catch {
    // 浏览器禁用存储时仍保留当前标签页内的闲置保护。
  }
}

function clearLastActivity(): void {
  try {
    localStorage.removeItem(AUTH_LAST_ACTIVITY_KEY);
  } catch {
    // ignore
  }
}

function parseSessionSyncMessage(value: string | null): SessionSyncMessage | undefined {
  if (!value) return undefined;
  try {
    const parsed = JSON.parse(value) as Partial<SessionSyncMessage>;
    if ((parsed.type !== 'login' && parsed.type !== 'logout') || typeof parsed.at !== 'number') {
      return undefined;
    }
    return {
      type: parsed.type,
      at: parsed.at,
      source: String(parsed.source || ''),
      reason: typeof parsed.reason === 'string' ? parsed.reason : undefined,
    };
  } catch {
    return undefined;
  }
}

/** 全局交易/登录上下文（包裹路由，供 LoginPage 与 MainLayout 共用） */
export function TradingProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [userId, setUserId] = useState<string | undefined>(undefined);
  const [authReady, setAuthReady] = useState(false);
  const [authError, setAuthError] = useState<string | undefined>();
  const authRequestGenerationRef = useRef(0);
  const [authExpiresAt, setAuthExpiresAt] = useState<string | undefined>();
  const [authNotice, setAuthNotice] = useState<string | undefined>();
  const [sessionWarning, setSessionWarning] = useState<SessionWarning | undefined>();
  const [resumeSessionId, setResumeSessionId] = useState<string | undefined>();
  const [activeSessionId, setActiveSessionId] = useState<string | undefined>(undefined);
  const [historyRefreshTick, setHistoryRefreshTick] = useState(0);
  const [newChatTick, setNewChatTick] = useState(0);
  const [portfolioRefreshTick, setPortfolioRefreshTick] = useState(0);

  const userIdRef = useRef<string | undefined>();
  const authExpiresAtRef = useRef<string | undefined>();
  const lastActivityRef = useRef<number | undefined>();
  const lastActivityWriteRef = useRef(0);
  const lastServerTouchRef = useRef(0);
  const serverTouchInFlightRef = useRef(false);
  const invalidatingRef = useRef(false);
  const [tabId] = useState(() =>
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random()}`,
  );
  const tabIdRef = useRef(tabId);
  const locationRef = useRef(location);
  const navigateRef = useRef(navigate);

  useEffect(() => {
    locationRef.current = location;
  }, [location]);

  useEffect(() => {
    navigateRef.current = navigate;
  }, [navigate]);

  const bumpHistoryRefresh = useCallback(() => {
    setHistoryRefreshTick((n) => n + 1);
  }, []);

  const bumpPortfolioRefresh = useCallback(() => {
    setPortfolioRefreshTick((n) => n + 1);
  }, []);

  const publishSessionSync = useCallback((type: SessionSyncMessage['type'], reason?: string) => {
    try {
      localStorage.setItem(
        AUTH_SESSION_SYNC_KEY,
        JSON.stringify({ type, reason, at: Date.now(), source: tabIdRef.current }),
      );
    } catch {
      // 跨标签同步不可用时不影响当前标签页。
    }
  }, []);

  const clearLocalSession = useCallback((notice?: string) => {
    authRequestGenerationRef.current += 1;
    setAuthReady(true);
    setAuthError(undefined);
    clearWeb3Auth();
    clearStoredTradingSessionId();
    clearLastActivity();
    userIdRef.current = undefined;
    authExpiresAtRef.current = undefined;
    lastActivityRef.current = undefined;
    lastServerTouchRef.current = 0;
    serverTouchInFlightRef.current = false;
    setUserId(undefined);
    setAuthExpiresAt(undefined);
    setResumeSessionId(undefined);
    setActiveSessionId(undefined);
    setSessionWarning(undefined);
    setAuthNotice(notice);
  }, []);

  const recordActivity = useCallback((force = false) => {
    if (!userIdRef.current || invalidatingRef.current) return;
    const now = Date.now();
    lastActivityRef.current = now;
    setSessionWarning((current) => (current?.source === 'idle' ? undefined : current));
    if (force || now - lastActivityWriteRef.current >= ACTIVITY_WRITE_INTERVAL_MS) {
      lastActivityWriteRef.current = now;
      writeLastActivity(now);
    }
  }, []);

  const activateSession = useCallback(
    (id: string, expiresAt?: string, options?: { broadcast?: boolean }) => {
      authRequestGenerationRef.current += 1;
      setAuthReady(true);
      setAuthError(undefined);
      invalidatingRef.current = false;
      userIdRef.current = id;
      authExpiresAtRef.current = expiresAt;
      setStoredTradingUserId(id);
      setUserId(id);
      setAuthExpiresAt(expiresAt);
      setAuthNotice(undefined);
      setSessionWarning(undefined);
      const now = Date.now();
      lastActivityRef.current = now;
      lastActivityWriteRef.current = now;
      lastServerTouchRef.current = now;
      serverTouchInFlightRef.current = false;
      writeLastActivity(now);
      if (options?.broadcast !== false) publishSessionSync('login');
    },
    [publishSessionSync],
  );

  const redirectToLogin = useCallback(() => {
    const current = locationRef.current;
    if (current.pathname === '/login') return;
    const from = encodeURIComponent(`${current.pathname}${current.search}`);
    navigateRef.current(`/login?from=${from}`, { replace: true });
  }, []);

  const invalidateSession = useCallback(
    (reason: 'idle' | 'server' | 'unauthorized', options?: { broadcast?: boolean; revoke?: boolean }) => {
      if (invalidatingRef.current || !userIdRef.current) return;
      invalidatingRef.current = true;
      const notice =
        reason === 'idle'
          ? `因 ${Math.round(IDLE_TIMEOUT_MS / 60_000)} 分钟未操作，账户已锁定。重新签名即可继续，历史记录不会丢失。`
          : '登录已过期，请重新签名继续。历史记录不会丢失。';
      if (options?.revoke !== false) void postWalletAuthLogout().catch(() => undefined);
      clearLocalSession(notice);
      if (options?.broadcast !== false) publishSessionSync('logout', reason);
      redirectToLogin();
    },
    [clearLocalSession, publishSessionSync, redirectToLogin],
  );

  const touchServerSession = useCallback(() => {
    const now = Date.now();
    const lastActivity = lastActivityRef.current ?? 0;
    if (
      !userIdRef.current ||
      invalidatingRef.current ||
      serverTouchInFlightRef.current ||
      now - lastServerTouchRef.current < SERVER_SESSION_TOUCH_INTERVAL_MS ||
      now - lastActivity > SERVER_SESSION_ACTIVE_WINDOW_MS
    ) {
      return;
    }
    const generation = authRequestGenerationRef.current;
    serverTouchInFlightRef.current = true;
    lastServerTouchRef.current = now;
    void getWalletAuthSession()
      .then((response) => {
        if (generation !== authRequestGenerationRef.current || !userIdRef.current || invalidatingRef.current) return;
        if (!response.ok || !response.user_id) {
          invalidateSession('unauthorized', { revoke: false });
          return;
        }
        authExpiresAtRef.current = response.expires_at;
        setAuthExpiresAt(response.expires_at);
      })
      .catch((error: unknown) => {
        if (generation !== authRequestGenerationRef.current) return;
        if (error instanceof ApiError && error.status === 401) {
          invalidateSession('unauthorized', { revoke: false });
        }
      })
      .finally(() => {
        if (generation === authRequestGenerationRef.current) serverTouchInFlightRef.current = false;
      });
  }, [invalidateSession]);

  const retryAuth = useCallback(async () => {
    const generation = ++authRequestGenerationRef.current;
    setAuthReady(false);
    setAuthError(undefined);
    try {
      const response = await getWalletAuthSession();
      if (generation !== authRequestGenerationRef.current) return;
      if (!response.ok || !response.user_id) throw new Error('Invalid session response');
      const storedActivity = readLastActivity();
      const deadline = evaluateSessionDeadline({
        now: Date.now(), lastActivityAt: storedActivity,
        serverExpiresAt: response.expires_at, idleTimeoutMs: IDLE_TIMEOUT_MS,
        warningWindowMs: DEFAULT_WARNING_WINDOW_MS,
      });
      if (storedActivity && deadline.expired) {
        userIdRef.current = response.user_id;
        invalidateSession(deadline.source === 'server' ? 'server' : 'idle');
        return;
      }
      activateSession(response.user_id, response.expires_at, { broadcast: false });
    } catch (error) {
      if (generation !== authRequestGenerationRef.current) return;
      if (error instanceof ApiError && error.status === 401) {
        clearLocalSession();
      } else {
        // A timeout/outage cannot prove logout. Preserve the saved session,
        // but keep protected actions unavailable until verification succeeds.
        setAuthError('暂时无法验证登录状态，请检查后端服务或网络后重试。');
      }
    }
  }, [activateSession, clearLocalSession, invalidateSession]);

  useEffect(() => {
    clearLegacyAuthStorage();
    void retryAuth();
    return () => { authRequestGenerationRef.current += 1; };
  }, [retryAuth]);

  useEffect(() => {
    if (!authError) return;
    const retry = () => { void retryAuth(); };
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [authError, retryAuth]);

  useEffect(() => {
    const handleInvalidated = () => invalidateSession('unauthorized');
    window.addEventListener(AUTH_SESSION_INVALIDATED_EVENT, handleInvalidated);
    return () => window.removeEventListener(AUTH_SESSION_INVALIDATED_EVENT, handleInvalidated);
  }, [invalidateSession]);

  useEffect(() => {
    const handleStorage = (event: StorageEvent) => {
      if (event.key === AUTH_LAST_ACTIVITY_KEY) {
        const activity = Number(event.newValue);
        if (Number.isFinite(activity) && activity > 0) lastActivityRef.current = activity;
        return;
      }
      if (event.key !== AUTH_SESSION_SYNC_KEY) return;
      const message = parseSessionSyncMessage(event.newValue);
      if (!message || message.source === tabIdRef.current) return;
      if (message.type === 'logout' && userIdRef.current) {
        invalidatingRef.current = true;
        clearLocalSession('账户已在另一个标签页退出，请重新签名继续。');
        redirectToLogin();
      }
    };
    window.addEventListener('storage', handleStorage);
    return () => window.removeEventListener('storage', handleStorage);
  }, [clearLocalSession, redirectToLogin]);

  useEffect(() => {
    if (!userId) return;

    const checkSessionDeadline = () => {
      if (!userIdRef.current || invalidatingRef.current) return;
      const deadline = evaluateSessionDeadline({
        now: Date.now(),
        lastActivityAt: lastActivityRef.current,
        serverExpiresAt: authExpiresAtRef.current,
        idleTimeoutMs: IDLE_TIMEOUT_MS,
        warningWindowMs: DEFAULT_WARNING_WINDOW_MS,
      });
      if (deadline.expired) {
        invalidateSession(deadline.source === 'server' ? 'server' : 'idle');
      } else if (deadline.warning && deadline.source && deadline.remainingMs !== undefined) {
        setSessionWarning({ source: deadline.source, remainingMs: deadline.remainingMs });
      } else {
        setSessionWarning(undefined);
      }
      touchServerSession();
    };

    const handleActivity = () => recordActivity();
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') checkSessionDeadline();
    };
    const activityEvents: Array<keyof WindowEventMap> = ['pointerdown', 'keydown', 'touchstart', 'scroll'];
    activityEvents.forEach((eventName) =>
      window.addEventListener(eventName, handleActivity, { passive: true }),
    );
    window.addEventListener('focus', checkSessionDeadline);
    document.addEventListener('visibilitychange', handleVisibility);
    const intervalId = window.setInterval(checkSessionDeadline, SESSION_CHECK_INTERVAL_MS);
    checkSessionDeadline();

    return () => {
      activityEvents.forEach((eventName) => window.removeEventListener(eventName, handleActivity));
      window.removeEventListener('focus', checkSessionDeadline);
      document.removeEventListener('visibilitychange', handleVisibility);
      window.clearInterval(intervalId);
    };
  }, [authExpiresAt, invalidateSession, recordActivity, touchServerSession, userId]);

  const handleLinked = useCallback(
    (id: string) => {
      activateSession(id);
      void getWalletAuthSession()
        .then((response) => {
          if (userIdRef.current === id && response.ok && response.user_id === id) {
            authExpiresAtRef.current = response.expires_at;
            setAuthExpiresAt(response.expires_at);
          }
        })
        .catch(() => undefined);
    },
    [activateSession],
  );

  const handleClear = useCallback(() => {
    const hadSession = Boolean(userIdRef.current);
    invalidatingRef.current = true;
    void postWalletAuthLogout().catch(() => undefined);
    clearLocalSession();
    if (hadSession) publishSessionSync('logout', 'manual');
  }, [clearLocalSession, publishSessionSync]);

  const { syncNow } = useWalletLinkSync(handleClear);

  const resumeConsumed = useCallback(() => setResumeSessionId(undefined), []);

  const continueChatSession = useCallback(
    (sessionId: string) => {
      setActiveSessionId(sessionId);
      setResumeSessionId(sessionId);
      navigateRef.current('/chat');
    },
    [],
  );

  const startNewChat = useCallback(() => {
    clearStoredTradingSessionId();
    setActiveSessionId(undefined);
    setResumeSessionId(undefined);
    setNewChatTick((n) => n + 1);
    navigateRef.current('/chat');
  }, []);

  const clearAuthNotice = useCallback(() => setAuthNotice(undefined), []);

  const isLoggedIn = Boolean(authReady && userId);

  const authValue = useMemo<AuthContextValue>(
    () => ({
      userId,
      authReady,
      authError,
      retryAuth,
      isLoggedIn,
      authNotice,
      clearAuthNotice,
      syncWalletNow: syncNow,
      onWeb3Login: handleLinked,
      logout: handleClear,
    }),
    [
      userId,
      authReady,
      authError,
      retryAuth,
      isLoggedIn,
      authNotice,
      clearAuthNotice,
      syncNow,
      handleLinked,
      handleClear,
    ],
  );

  const refreshValue = useMemo<RefreshSignalsValue>(
    () => ({
      historyRefreshTick,
      bumpHistoryRefresh,
      portfolioRefreshTick,
      bumpPortfolioRefresh,
      newChatTick,
    }),
    [
      historyRefreshTick,
      bumpHistoryRefresh,
      portfolioRefreshTick,
      bumpPortfolioRefresh,
      newChatTick,
    ],
  );

  const sessionValue = useMemo<SessionNavValue>(
    () => ({
      activeSessionId,
      setActiveSessionId,
      resumeSessionId,
      onResumeConsumed: resumeConsumed,
      continueChatSession,
      startNewChat,
    }),
    [
      activeSessionId,
      resumeSessionId,
      resumeConsumed,
      continueChatSession,
      startNewChat,
    ],
  );

  const value = useMemo<TradingContextValue>(
    () => ({
      ...authValue,
      ...refreshValue,
      ...sessionValue,
    }),
    [authValue, refreshValue, sessionValue],
  );

  const warningMinutes = sessionWarning
    ? Math.max(1, Math.ceil(sessionWarning.remainingMs / 60_000))
    : undefined;

  const content = (
    <>
      {children}
      {userId && sessionWarning && warningMinutes && (
        <aside className="session-expiry-warning" role="status" aria-live="polite">
          <div>
            <strong>{sessionWarning.source === 'idle' ? '即将锁定账户' : '登录即将过期'}</strong>
            <span>
              {sessionWarning.source === 'idle'
                ? `你已闲置较久，约 ${warningMinutes} 分钟后需要重新签名。`
                : `约 ${warningMinutes} 分钟后需要重新签名继续使用。`}
            </span>
          </div>
          {sessionWarning.source === 'idle' && (
            <button type="button" onClick={() => recordActivity(true)}>
              继续使用
            </button>
          )}
        </aside>
      )}
    </>
  );

  // When running under legacy unit harnesses that mock only TradingContext,
  // avoid crashing on missing sub-providers while always nesting them at runtime.
  const nested = AuthContext && RefreshSignalsContext && SessionNavContext ? (
    <AuthContext.Provider value={authValue}>
      <RefreshSignalsContext.Provider value={refreshValue}>
        <SessionNavContext.Provider value={sessionValue}>
          {content}
        </SessionNavContext.Provider>
      </RefreshSignalsContext.Provider>
    </AuthContext.Provider>
  ) : content;

  return (
    <TradingContext.Provider value={value}>
      {nested}
    </TradingContext.Provider>
  );
}
