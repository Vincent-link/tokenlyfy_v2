import { Component, Suspense, lazy, useEffect, useRef, useState } from 'react';
import { QueryClientProvider, useQueryClient } from '@tanstack/react-query';
import { BrowserRouter, Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { appQueryClient } from './config/queryClient';
import { SolanaProviders } from './config/solana';
import { AppSidebar } from './components/AppSidebar';
import { UnifiedWalletBar } from './components/UnifiedWalletBar';
import { AlertNotificationCenter } from './components/AlertNotificationCenter';
import { LanguageToggle } from './components/LanguageToggle';
import { RequireAuth } from './components/RequireAuth';
import { useAuthContext } from './context/TradingContext';
import { TradingProvider } from './context/TradingProvider';
import { getLocale, pickText } from './i18n';
import { I18nProvider, useI18n } from './i18n/I18nContext';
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
const SHOW_EXECUTION_AUDIT = import.meta.env.VITE_ENABLE_EXECUTION_AUDIT === '1';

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
    console.error('[Noa] Page render failed');
  }

  render() {
    if (this.state.hasError && this.state.error) {
      const locale = getLocale();
      const presentation = buildErrorPresentation(this.state.error, import.meta.env.DEV, locale);
      return (
        <div className="error-boundary-dark" role="alert" aria-live="assertive">
          <div className="error-boundary-icon" aria-hidden>!</div>
          <p className="error-boundary-eyebrow">NOA RECOVERY</p>
          <h2>{presentation.title}</h2>
          <p>{presentation.message}</p>
          {presentation.diagnostics ? (
            <details>
              <summary>{pickText('开发诊断信息', 'Developer diagnostics', locale)}</summary>
              <pre>{presentation.diagnostics}</pre>
            </details>
          ) : null}
          <div className="error-boundary-actions">
            <button type="button" className="primary" onClick={() => window.location.reload()}>
              {pickText('重新加载', 'Reload', locale)}
            </button>
            <button type="button" onClick={() => window.location.assign('/chat')}>
              {pickText('返回对话', 'Back to Chat', locale)}
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

function MainLayout() {
  const { pick } = useI18n();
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
              aria-label={
                mobileNavOpen
                  ? pick('关闭导航菜单', 'Close navigation menu')
                  : pick('打开导航菜单', 'Open navigation menu')
              }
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
            <LanguageToggle />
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
  const { pick } = useI18n();
  const defaultRoute = (import.meta.env.VITE_DEFAULT_ROUTE || 'chat').replace(/^\/+/, '');
  return (
    <Suspense fallback={<div className="route-loading">{pick('正在加载…', 'Loading…')}</div>}>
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
          <Route
            path="execution-guard"
            element={SHOW_EXECUTION_AUDIT ? <ExecutionGuardPage /> : <Navigate to="/chat" replace />}
          />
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
        predicate: (query) =>
          query.queryKey[0] !== 'asset-discovery' && query.queryKey[0] !== 'execution-audit',
      });
    }
  }, [queryClient, userId]);

  return null;
}

function App() {
  return (
    <I18nProvider>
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
    </I18nProvider>
  );
}

export default App;
