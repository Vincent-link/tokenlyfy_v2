import { Component, useCallback, useEffect, useMemo, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useNavigate } from 'react-router-dom';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { Chat } from './components/Chat';
import { SessionHistory } from './components/SessionHistory';
import { Portfolio } from './components/Portfolio';
import { PlaceholderPage } from './pages/PlaceholderPage';
import { RequireWallet } from './components/RequireWallet';
import { TradingContext } from './context/TradingContext';
import { useWalletLinkSync } from './hooks/useWalletLinkSync';
import {
  clearLegacyAuthStorage,
  clearStoredTradingSessionId,
  clearStoredTradingUserId,
  getStoredTradingUserId,
  setStoredTradingUserId,
} from './lib/tradingUserId';
import './App.css';

const queryClient = new QueryClient();

const REFERRAL = (import.meta.env.VITE_REFERRAL_CODE as string | undefined)?.trim() || '—';

class ErrorBoundary extends Component<{ children: React.ReactNode }, { hasError: boolean; error?: Error }> {
  state = { hasError: false, error: undefined as Error | undefined };

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[Tokenlyfy] ErrorBoundary caught:', error, info);
  }

  render() {
    if (this.state.hasError && this.state.error) {
      return (
        <div className="error-boundary-dark">
          <h2>页面加载出错</h2>
          <p>{this.state.error.message}</p>
          <pre>{this.state.error.stack}</pre>
          <p>请检查 Phantom 扩展是否已安装，以及 .env 中 VITE_SOLANA_RPC_URL 等配置。</p>
        </div>
      );
    }
    return this.props.children;
  }
}

function MainLayout() {
  const navigate = useNavigate();
  const [userId, setUserId] = useState<string | undefined>(() => getStoredTradingUserId());
  const [resumeSessionId, setResumeSessionId] = useState<string | undefined>();
  useEffect(() => {
    clearLegacyAuthStorage();
  }, []);

  const handleLinked = useCallback((id: string) => {
    setStoredTradingUserId(id);
    setUserId(id);
  }, []);

  const handleClear = useCallback(() => {
    clearStoredTradingUserId();
    clearStoredTradingSessionId();
    setUserId(undefined);
    setResumeSessionId(undefined);
  }, []);

  const { syncNow } = useWalletLinkSync(handleLinked, handleClear);

  const resumeConsumed = useCallback(() => setResumeSessionId(undefined), []);

  const continueChatSession = useCallback(
    (sessionId: string) => {
      setResumeSessionId(sessionId);
      navigate('/chat');
    },
    [navigate],
  );

  const ctxValue = useMemo(
    () => ({
      userId,
      resumeSessionId,
      onResumeConsumed: resumeConsumed,
      continueChatSession,
      syncWalletNow: syncNow,
    }),
    [userId, resumeSessionId, resumeConsumed, continueChatSession, syncNow],
  );

  return (
    <TradingContext.Provider value={ctxValue}>
      <div className="app-shell">
        <AppSidebar />
        <div className="app-main-column">
          <header className="topbar">
            <div className="topbar-left">
              <span className="referral-tag">推荐：{REFERRAL}</span>
            </div>
            <div className="topbar-right">
              <UnifiedWalletBar />
            </div>
          </header>
          <main className="main">
            <Outlet />
          </main>
        </div>
      </div>
    </TradingContext.Provider>
  );
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<Navigate to="/chat" replace />} />
      <Route path="/register" element={<Navigate to="/chat" replace />} />
      <Route path="/" element={<MainLayout />}>
        <Route index element={<Navigate to="chat" replace />} />
        <Route
          path="chat"
          element={
            <RequireWallet>
              <Chat />
            </RequireWallet>
          }
        />
        <Route
          path="portfolio"
          element={
            <RequireWallet>
              <Portfolio />
            </RequireWallet>
          }
        />
        <Route
          path="history"
          element={
            <RequireWallet>
              <SessionHistory />
            </RequireWallet>
          }
        />
        <Route path="arena" element={<PlaceholderPage title="交易竞技场" />} />
        <Route path="points" element={<PlaceholderPage title="积分" />} />
        <Route path="referral" element={<PlaceholderPage title="推荐" />} />
        <Route path="settings" element={<PlaceholderPage title="设置" />} />
        <Route path="*" element={<Navigate to="/chat" replace />} />
      </Route>
    </Routes>
  );
}

function App() {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <SolanaProviders>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </SolanaProviders>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
