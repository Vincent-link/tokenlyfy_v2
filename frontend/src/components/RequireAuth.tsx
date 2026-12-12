import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useTradingContext } from '../context/TradingContext';

/** 需 Web3 签名登录；未登录跳转 /login（仿 heyelsa Portfolio 行为） */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { isLoggedIn, authReady, authError, retryAuth } = useTradingContext();
  const location = useLocation();

  if (!authReady) {
    return (
      <div className="auth-loading">
        <p role="status">{authError || '正在验证登录状态…'}</p>
        {authError && <button type="button" onClick={() => void retryAuth()}>重试验证</button>}
      </div>
    );
  }

  if (!isLoggedIn) {
    const from = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?from=${from}`} replace />;
  }

  return <>{children}</>;
}
