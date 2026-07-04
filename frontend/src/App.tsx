import { Component } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes } from 'react-router-dom';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { Chat } from './components/Chat';
import { SessionHistory } from './components/SessionHistory';
import { Portfolio } from './components/Portfolio';
import { PlaceholderPage } from './pages/PlaceholderPage';
import { LoginPage } from './pages/LoginPage';
import { RequireAuth } from './components/RequireAuth';
import { TradingProvider } from './context/TradingProvider';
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
  return (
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
  );
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<Navigate to="/login" replace />} />
      <Route path="/" element={<MainLayout />}>
        <Route index element={<Navigate to="chat" replace />} />
        <Route path="chat" element={<Chat />} />
        <Route
          path="portfolio"
          element={
            <RequireAuth>
              <Portfolio />
            </RequireAuth>
          }
        />
        <Route
          path="history"
          element={
            <RequireAuth>
              <SessionHistory />
            </RequireAuth>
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
            <TradingProvider>
              <AppRoutes />
            </TradingProvider>
          </BrowserRouter>
        </SolanaProviders>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
