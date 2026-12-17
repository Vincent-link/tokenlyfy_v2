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

export interface ActiveWalletSession {
  source: 'embedded' | 'browser' | 'none';
  address: string | undefined;
  connected: boolean;
  walletName: string | undefined;
  connectionState: WalletSessionConnectionState;
}

/** Resolve active signing wallet state across browser Wallet Standard extensions and Privy embedded wallets. */
export function resolveActiveWalletSession(input: {
  userId: string | undefined;
  browserAddress: string | undefined;
  browserConnected: boolean;
  browserWalletName?: string;
  embeddedAddress?: string | null;
  embeddedAuthenticated?: boolean;
  embeddedWalletName?: string;
}): ActiveWalletSession {
  const sessionAddress = addressFromTradingUserId(input.userId);
  const embeddedAddr =
    input.embeddedAuthenticated && input.embeddedAddress ? input.embeddedAddress : undefined;
  const browserAddr = input.browserConnected ? input.browserAddress : undefined;

  let source: 'embedded' | 'browser' | 'none' = 'none';
  if (sessionAddress) {
    if (embeddedAddr === sessionAddress) {
      source = 'embedded';
    } else if (browserAddr) {
      source = 'browser';
    } else {
      // Do not fall back to an unrelated Privy wallet while a browser-wallet
      // session is disconnected; preserve the Reconnect action instead of 'mismatch'.
      source = 'none';
    }
  } else if (browserAddr) {
    source = 'browser';
  } else if (embeddedAddr) {
    source = 'embedded';
  }

  const address = source === 'embedded' ? embeddedAddr : source === 'browser' ? browserAddr : undefined;
  const connected = source !== 'none' && Boolean(address);
  const walletName =
    source === 'embedded'
      ? input.embeddedWalletName || 'Privy'
      : source === 'browser'
        ? input.browserWalletName
        : undefined;

  return {
    source,
    address,
    connected,
    walletName,
    connectionState: getWalletSessionConnectionState(input.userId, address, connected),
  };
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
