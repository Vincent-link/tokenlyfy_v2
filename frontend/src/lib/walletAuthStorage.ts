/** Web3 登录态本地存储：仅保存非敏感 user_id；会话凭证只存在 HttpOnly Cookie。 */

const USER_KEY = 'tokenlyfy_trading_user_id';
const AUTH_TOKEN_KEY = 'tokenlyfy_web3_auth_token';

export type WalletSessionConnectionState = 'connected' | 'disconnected' | 'mismatch';

/** Extract the address encoded by the backend Web3 user id. */
export function addressFromTradingUserId(userId?: string): string | undefined {
  const value = userId?.trim();
  if (!value) return undefined;
  return value.replace(/^addr_sol_/, '').replace(/^addr_evm_/, '') || undefined;
}

/** Transactions require a connected browser wallet matching the SIWS login address. */
export function getWalletSessionConnectionState(
  userId: string | undefined,
  walletAddress: string | undefined,
  connected: boolean,
): WalletSessionConnectionState {
  if (!connected || !walletAddress) return 'disconnected';
  const sessionAddress = addressFromTradingUserId(userId);
  if (sessionAddress && sessionAddress !== walletAddress) return 'mismatch';
  return 'connected';
}

export function getStoredTradingUserId(): string | undefined {
  try {
    return localStorage.getItem(USER_KEY)?.trim() || undefined;
  } catch {
    return undefined;
  }
}

export function setStoredTradingUserId(userId: string): void {
  try {
    localStorage.setItem(USER_KEY, userId);
  } catch {
    /* ignore */
  }
}

export function clearStoredTradingUserId(): void {
  try {
    localStorage.removeItem(USER_KEY);
  } catch {
    /* ignore */
  }
}

function clearLegacyStoredAuthToken(): void {
  try {
    localStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

export function clearWeb3Auth(): void {
  clearLegacyStoredAuthToken();
  clearStoredTradingUserId();
}
