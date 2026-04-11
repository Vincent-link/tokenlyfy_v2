import { Component, useCallback, useMemo, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useNavigate } from 'react-router-dom';
import { WagmiProvider, wagmiConfig } from './config/web3modal';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { ConnectWalletModal } from './components/ConnectWalletModal';
import { Chat } from './components/Chat';
import { SessionHistory } from './components/SessionHistory';
import { Portfolio } from './components/Portfolio';
import { PlaceholderPage } from './pages/PlaceholderPage';
import { TradingContext } from './context/TradingContext';
import { useWalletLinkSync } from './hooks/useWalletLinkSync';
import {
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
          <p>请检查 .env 中 VITE_WALLETCONNECT_PROJECT_ID 等配置。</p>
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
  const [connectModal, setConnectModal] = useState<{ open: boolean; reason?: string }>({ open: false });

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

  const requestConnectWallet = useCallback((reason?: string) => {
    setConnectModal({ open: true, reason });
  }, []);

  const ctxValue = useMemo(
    () => ({
      userId,
      resumeSessionId,
      onResumeConsumed: resumeConsumed,
      continueChatSession,
      requestConnectWallet,
      syncWalletNow: syncNow,
    }),
    [userId, resumeSessionId, resumeConsumed, continueChatSession, requestConnectWallet, syncNow],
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
            <UnifiedWalletBar onOpenConnectModal={() => setConnectModal({ open: true })} />
          </header>
          <ConnectWalletModal
            open={connectModal.open}
            reason={connectModal.reason}
            onClose={() => setConnectModal({ open: false })}
          />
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
      <Route path="/" element={<MainLayout />}>
        <Route index element={<Navigate to="chat" replace />} />
        <Route path="chat" element={<Chat />} />
        <Route path="portfolio" element={<Portfolio />} />
        <Route path="history" element={<SessionHistory />} />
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
          <WagmiProvider config={wagmiConfig} reconnectOnMount={false}>
            <BrowserRouter>
              <AppRoutes />
            </BrowserRouter>
          </WagmiProvider>
        </SolanaProviders>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
