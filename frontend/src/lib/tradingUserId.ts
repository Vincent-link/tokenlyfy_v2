/** 链上交易助手 user_id（与 POST /wallet/link 响应一致，如 addr_evm_* / addr_sol_*） */

const STORAGE_KEY = 'tokenlyfy_trading_user_id';

export function getStoredTradingUserId(): string | undefined {
  try {
    const v = localStorage.getItem(STORAGE_KEY)?.trim();
    if (!v) return undefined;
    if (v.startsWith('auth_')) {
      localStorage.removeItem(STORAGE_KEY);
      return undefined;
    }
    return v;
  } catch {
    return undefined;
  }
}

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

export function setStoredTradingUserId(userId: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, userId);
  } catch {
    /* ignore */
  }
}

export function clearStoredTradingUserId(): void {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* ignore */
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
