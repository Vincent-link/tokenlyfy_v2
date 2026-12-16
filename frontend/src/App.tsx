import { Component, Suspense, lazy, useEffect, useRef, useState } from 'react';
import { QueryClientProvider, useQueryClient } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { appQueryClient } from './config/queryClient';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { AlertNotificationCenter } from './components/AlertNotificationCenter';
import { RequireAuth } from './components/RequireAuth';
import { useAuthContext } from './context/TradingContext';
import { TradingProvider } from './context/TradingProvider';
import { buildErrorPresentation } from './lib/errorPresentation';
import './App.css';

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
const ExecutionGuardPage = lazy(() =>
  import('./pages/ExecutionGuardPage').then((module) => ({ default: module.ExecutionGuardPage })),
);

class ErrorBoundary extends Component<{ children: React.ReactNode }, { hasError: boolean; error?: Error }> {
  state = { hasError: false, error: undefined as Error | undefined };

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    if (import.meta.env.DEV) {
      console.error('[Noa] ErrorBoundary caught:', error, info);
      return;
    }
    console.error('[Noa] 页面渲染失败');
  }

  render() {
    if (this.state.hasError && this.state.error) {
      const presentation = buildErrorPresentation(this.state.error, import.meta.env.DEV);
      return (
        <div className="error-boundary-dark" role="alert" aria-live="assertive">
          <div className="error-boundary-icon" aria-hidden>!</div>
          <p className="error-boundary-eyebrow">NOA RECOVERY</p>
          <h2>{presentation.title}</h2>
          <p>{presentation.message}</p>
          {presentation.diagnostics ? (
            <details>
              <summary>开发诊断信息</summary>
              <pre>{presentation.diagnostics}</pre>
            </details>
          ) : null}
          <div className="error-boundary-actions">
            <button type="button" className="primary" onClick={() => window.location.reload()}>
              重新加载
            </button>
            <button type="button" onClick={() => window.location.assign('/chat')}>
              返回对话
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

function MainLayout() {
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const location = useLocation();

  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileNavOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileNavOpen]);

  return (
    <div className="app-shell">
      {mobileNavOpen && (
        <div
          className="mobile-sidebar-backdrop"
          aria-hidden="true"
          onClick={() => setMobileNavOpen(false)}
        />
      )}
      <AppSidebar
        mobileOpen={mobileNavOpen}
        onCloseMobile={() => setMobileNavOpen(false)}
      />
      <div className="app-main-column">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              aria-label={mobileNavOpen ? '关闭导航菜单' : '打开导航菜单'}
              aria-expanded={mobileNavOpen}
              aria-controls="app-sidebar-nav"
              onClick={() => setMobileNavOpen((open) => !open)}
            >
              <span aria-hidden="true">☰</span>
            </button>
            <span className="topbar-mobile-brand" aria-hidden="true">
              <span className="topbar-mobile-logo">◉</span>
              <span>Noa</span>
            </span>
          </div>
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
  const defaultRoute = (import.meta.env.VITE_DEFAULT_ROUTE || 'chat').replace(/^\/+/, '');
  return (
    <Suspense fallback={<div className="route-loading">正在加载…</div>}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<Navigate to="/login" replace />} />
        <Route path="/" element={<MainLayout />}>
          <Route index element={<Navigate to={defaultRoute} replace />} />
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
          <Route path="execution-guard" element={<ExecutionGuardPage />} />
          <Route path="points" element={<Navigate to="/chat" replace />} />
          <Route path="referral" element={<Navigate to="/chat" replace />} />
          <Route path="settings" element={<Navigate to="/chat" replace />} />
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Route>
      </Routes>
    </Suspense>
  );
}

function QueryCacheSync() {
  const { userId } = useAuthContext();
  const queryClient = useQueryClient();
  const previousUserIdRef = useRef<string | undefined>(userId);

  useEffect(() => {
    const previous = previousUserIdRef.current;
    previousUserIdRef.current = userId;
    // Only clear account-scoped caches on logout or wallet account switch,
    // never on initial hydration (undefined -> userId) which would wipe
    // public queries already fetched on mount (e.g. /discover).
    if (previous && previous !== userId) {
      queryClient.removeQueries({
        predicate: (query) => query.queryKey[0] !== 'asset-discovery',
      });
    }
  }, [queryClient, userId]);

  return null;
}

function App() {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={appQueryClient}>
        <SolanaProviders>
          <BrowserRouter>
            <TradingProvider>
              <QueryCacheSync />
              <AppRoutes />
            </TradingProvider>
          </BrowserRouter>
        </SolanaProviders>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}

export default App;
