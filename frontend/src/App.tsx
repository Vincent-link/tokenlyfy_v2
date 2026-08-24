import { Component, Suspense, lazy } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes } from 'react-router-dom';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { AlertNotificationCenter } from './components/AlertNotificationCenter';
import { RequireAuth } from './components/RequireAuth';
import { TradingProvider } from './context/TradingProvider';
import './App.css';

const queryClient = new QueryClient();
const Chat = lazy(() => import('./components/Chat').then((module) => ({ default: module.Chat })));
const SessionHistory = lazy(() =>
  import('./components/SessionHistory').then((module) => ({ default: module.SessionHistory })),
);
const Portfolio = lazy(() =>
  import('./components/Portfolio').then((module) => ({ default: module.Portfolio })),
);
const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((module) => ({ default: module.LoginPage })),
);
const AssetDiscoveryPage = lazy(() =>
  import('./pages/AssetDiscoveryPage').then((module) => ({ default: module.AssetDiscoveryPage })),
);
const AlertsPage = lazy(() =>
  import('./pages/AlertsPage').then((module) => ({ default: module.AlertsPage })),
);

class ErrorBoundary extends Component<{ children: React.ReactNode }, { hasError: boolean; error?: Error }> {
  state = { hasError: false, error: undefined as Error | undefined };

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('[Noa] ErrorBoundary caught:', error, info);
  }

  render() {
    if (this.state.hasError && this.state.error) {
      return (
        <div className="error-boundary-dark">
          <h2>页面加载出错</h2>
          <p>{this.state.error.message}</p>
          <pre>{this.state.error.stack}</pre>
          <p>请检查 Solana 钱包是否已安装，以及 .env 中 VITE_SOLANA_RPC_URL 等配置。</p>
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
          <div className="topbar-left" aria-hidden />
          <div className="topbar-right">
            <AlertNotificationCenter />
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
    <Suspense fallback={<div className="route-loading">正在加载…</div>}>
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
          <Route
            path="alerts"
            element={
              <RequireAuth>
                <AlertsPage />
              </RequireAuth>
            }
          />
          <Route path="arena" element={<Navigate to="/chat" replace />} />
          <Route path="discover" element={<AssetDiscoveryPage />} />
          <Route path="points" element={<Navigate to="/chat" replace />} />
          <Route path="referral" element={<Navigate to="/chat" replace />} />
          <Route path="settings" element={<Navigate to="/chat" replace />} />
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Route>
      </Routes>
    </Suspense>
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
