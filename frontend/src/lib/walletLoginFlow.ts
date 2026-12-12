import { ApiError, ApiRequestAbortedError } from '../api/client.ts';

export const WALLET_DISCOVERY_TIMEOUT_MS = 1_200;
export const WALLET_ADDRESS_TIMEOUT_MS = 3_000;

export interface TimeoutClock {
  setTimeout(callback: () => void, delayMs: number): number;
  clearTimeout(timerId: number): void;
}

export interface ConnectableWalletAdapter {
  connected: boolean;
  connect(): Promise<void>;
}

type Sleep = (delayMs: number) => Promise<void>;

function browserClock(): TimeoutClock {
  return {
    setTimeout: (callback, delayMs) => window.setTimeout(callback, delayMs),
    clearTimeout: (timerId) => window.clearTimeout(timerId),
  };
}

function browserSleep(delayMs: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, delayMs));
}

/** Race a wallet request against a timeout without leaving a stale timer behind. */
export function withCleanTimeout<T>(
  promise: Promise<T>,
  timeoutMs: number,
  timeoutMessage: string,
  clock: TimeoutClock = browserClock(),
): Promise<T> {
  let timerId: number | null = null;
  const timeout = new Promise<never>((_, reject) => {
    timerId = clock.setTimeout(() => reject(new Error(timeoutMessage)), timeoutMs);
  });
  return Promise.race([promise, timeout]).finally(() => {
    if (timerId !== null) clock.clearTimeout(timerId);
  });
}

/**
 * Keep wallet selection and connect() in the same click task. Wallet extensions can
 * reject or block popups after a macrotask boundary because user activation is lost.
 */
export function beginWalletConnection(
  adapter: ConnectableWalletAdapter,
  selectWallet: (() => void) | undefined,
  timeoutMs: number,
  timeoutMessage: string,
  clock?: TimeoutClock,
): Promise<void> {
  selectWallet?.();
  if (adapter.connected) return Promise.resolve();
  return withCleanTimeout(adapter.connect(), timeoutMs, timeoutMessage, clock);
}

/** Wait briefly for Wallet Standard providers that register just after page load. */
export async function waitForWalletRegistration<T>(
  findWallet: () => T | undefined,
  options: {
    timeoutMs?: number;
    pollMs?: number;
    sleep?: Sleep;
  } = {},
): Promise<T | undefined> {
  const timeoutMs = Math.max(0, options.timeoutMs ?? WALLET_DISCOVERY_TIMEOUT_MS);
  const pollMs = Math.max(1, options.pollMs ?? 75);
  const sleep = options.sleep ?? browserSleep;
  let elapsedMs = 0;

  while (elapsedMs < timeoutMs) {
    const wallet = findWallet();
    if (wallet) return wallet;
    const delayMs = Math.min(pollMs, timeoutMs - elapsedMs);
    await sleep(delayMs);
    elapsedMs += delayMs;
  }
  return findWallet();
}

/** Wallet adapters sometimes resolve connect() before publicKey reaches React. */
export async function waitForWalletAddress(
  getAddress: () => string | null | undefined,
  options: {
    timeoutMs?: number;
    pollMs?: number;
    sleep?: Sleep;
  } = {},
): Promise<string | null> {
  const address = await waitForWalletRegistration(
    () => {
      const value = getAddress()?.trim();
      return value || undefined;
    },
    {
      timeoutMs: options.timeoutMs ?? WALLET_ADDRESS_TIMEOUT_MS,
      pollMs: options.pollMs ?? 50,
      sleep: options.sleep,
    },
  );
  return address ?? null;
}

export type WalletLoginPhase = 'connect' | 'challenge' | 'sign' | 'verify';

/** Convert adapter/browser-specific failures into actionable, non-technical copy. */
export function walletLoginErrorMessage(
  error: unknown,
  phase: WalletLoginPhase,
  walletName = 'Solana 钱包',
): string {
  // A proxy/server failure is not a wallet failure, even if its body is empty.
  if (error instanceof ApiError) {
    if (error.status >= 500) {
      return '登录服务暂时不可用，请稍后重试。';
    }
    if (error.status === 429) return '登录请求过于频繁，请稍后重试。';
    return '登录验证未通过，请重新点击钱包登录，获取新的登录请求。';
  }
  if (error instanceof ApiRequestAbortedError && error.reason === 'request_timeout') {
    return '登录服务响应超时，请检查服务状态后重试。';
  }
  const errorName = error instanceof Error ? error.name : '';
  const raw = error instanceof Error ? error.message : String(error ?? '');
  const text = `${errorName} ${raw}`.trim();

  if (/仅允许在 HTTPS/.test(raw)) {
    return '钱包登录仅支持 HTTPS 或本机 localhost，请通过安全地址访问。';
  }
  if (/未检测到 .+。请先安装/.test(raw)) {
    return `未检测到 ${walletName}。请先安装并启用钱包插件，解锁后刷新页面再试。`;
  }
  if (/浏览器拦截了.+弹窗/.test(raw)) {
    return `浏览器拦截了 ${walletName} 弹窗。请允许本站弹窗后重新点击登录。`;
  }
  if (/已响应，但没有返回账户地址/.test(raw)) {
    return `${walletName} 已响应，但没有返回账户地址。请先解锁钱包、选择账户并授权本站，然后重试。`;
  }
  if (/WalletNotReady|not\s+(ready|found|installed)|provider.*not.*found/i.test(text)) {
    return `未检测到 ${walletName}。请先安装并启用钱包插件，解锁后刷新页面再试。`;
  }
  if (/WalletWindowBlocked|popup.*block|window.*block/i.test(text)) {
    return `浏览器拦截了 ${walletName} 弹窗。请允许本站弹窗后重新点击登录。`;
  }
  if (/WalletWindowClosed|window.*closed|popup.*closed/i.test(text)) {
    return `${walletName} 窗口已关闭，本次没有登录。请重新点击登录。`;
  }
  if (/reject|denied|declined|cancel|用户拒绝|用户取消|4001/i.test(text)) {
    return `你已取消 ${walletName} 的授权或签名，本次没有登录。`;
  }
  if (/locked|unlock/i.test(text)) {
    return `${walletName} 可能尚未解锁。请先解锁并选择账户，然后重试。`;
  }
  if (/未返回钱包地址|public\s*key|account.*address/i.test(text)) {
    return `${walletName} 已响应，但没有返回账户地址。请先解锁钱包、选择账户并授权本站，然后重试。`;
  }
  if (/timeout|timed out|超时/i.test(text)) {
    return `${walletName} 响应超时。请确认钱包已解锁、弹窗未被拦截，然后重试。`;
  }
  if (/network|fetch|failed to fetch/i.test(text)) {
    return '登录服务暂时无法连接，请检查网络后重试。';
  }
  if (/无法读取已选择的钱包适配器|签名账户与连接账户不一致|不支持消息签名|获取登录 nonce|签名登录失败/.test(raw)) {
    if (/签名账户与连接账户不一致/.test(raw)) {
      return '钱包签名账户与当前连接账户不一致，请重新选择账户后登录。';
    }
    if (/不支持消息签名/.test(raw)) {
      return `当前 ${walletName} 不支持登录所需的消息签名。`;
    }
    return '登录服务暂时无法完成请求，请稍后重试。';
  }

  if (phase === 'challenge' || phase === 'verify') {
    return '登录服务暂时无法完成请求，请稍后重试。';
  }
  const action = phase === 'connect' ? '连接钱包' : '签名登录';
  return `${action}失败，请检查钱包状态后重试。`;
}
