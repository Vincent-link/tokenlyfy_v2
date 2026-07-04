/** 链上交易助手 user_id 与会话 ID 本地存储（Web3 登录后写入）。 */

export {
  getStoredTradingUserId,
  setStoredTradingUserId,
  clearStoredTradingUserId,
  getStoredAuthToken,
  setStoredAuthToken,
  clearStoredAuthToken,
  clearWeb3Auth,
  hasWeb3Auth,
} from './walletAuthStorage';

/** 清理旧版邮箱/Google 登录留下的 localStorage */
export function clearLegacyAuthStorage(): void {
  for (const key of ['tokenlyfy_auth_token', 'tokenlyfy_auth_user']) {
    try {
      localStorage.removeItem(key);
    } catch {
      /* ignore */
    }
  }
}


const SESSION_KEY = 'tokenlyfy_trading_session_id';

export function getStoredTradingSessionId(): string | undefined {
  try {
    const v = localStorage.getItem(SESSION_KEY)?.trim();
    return v || undefined;
  } catch {
    return undefined;
  }
}

export function setStoredTradingSessionId(sessionId: string): void {
  try {
    localStorage.setItem(SESSION_KEY, sessionId);
  } catch {
    /* ignore */
  }
}

export function clearStoredTradingSessionId(): void {
  try {
    localStorage.removeItem(SESSION_KEY);
  } catch {
    /* ignore */
  }
}
