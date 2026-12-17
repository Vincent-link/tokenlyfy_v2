import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuthContext } from '../context/TradingContext';
import { useI18n } from '../i18n/I18nContext';

/** 需 Web3 签名登录；未登录跳转 /login（仿 heyelsa Portfolio 行为） */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { pick } = useI18n();
  const { isLoggedIn, authReady, authError, retryAuth } = useAuthContext();
  const location = useLocation();

  if (!authReady) {
    return (
      <div className="auth-loading">
        <p role="status">{authError || pick('正在验证登录状态…', 'Checking session status…')}</p>
        {authError && (
          <button type="button" onClick={() => void retryAuth()}>
            {pick('重试验证', 'Retry')}
          </button>
        )}
      </div>
    );
  }

  if (!isLoggedIn) {
    const from = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?from=${from}`} replace />;
  }

  return <>{children}</>;
}
