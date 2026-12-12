export const AUTH_SESSION_INVALIDATED_EVENT = 'tokenlyfy:auth-session-invalidated';
export const AUTH_SESSION_SYNC_KEY = 'tokenlyfy_auth_session_sync';
export const AUTH_LAST_ACTIVITY_KEY = 'tokenlyfy_auth_last_activity_at';

export const DEFAULT_IDLE_TIMEOUT_MS = 60 * 60 * 1000;
export const DEFAULT_WARNING_WINDOW_MS = 5 * 60 * 1000;

export type SessionDeadlineSource = 'idle' | 'server';

export interface SessionDeadlineState {
  expired: boolean;
  source?: SessionDeadlineSource;
  remainingMs?: number;
  warning: boolean;
}

function finiteTimestamp(value?: number | string | null): number | undefined {
  if (typeof value === 'number') return Number.isFinite(value) ? value : undefined;
  if (!value) return undefined;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : undefined;
}

export function resolveIdleTimeoutMs(raw?: string): number {
  const minutes = Number(raw);
  if (!Number.isFinite(minutes) || minutes <= 0) return DEFAULT_IDLE_TIMEOUT_MS;
  return Math.min(Math.max(minutes * 60 * 1000, 60_000), 24 * 60 * 60 * 1000);
}

export function evaluateSessionDeadline({
  now,
  lastActivityAt,
  serverExpiresAt,
  idleTimeoutMs = DEFAULT_IDLE_TIMEOUT_MS,
  warningWindowMs = DEFAULT_WARNING_WINDOW_MS,
}: {
  now: number;
  lastActivityAt?: number | null;
  serverExpiresAt?: string | number | null;
  idleTimeoutMs?: number;
  warningWindowMs?: number;
}): SessionDeadlineState {
  const idleBase = finiteTimestamp(lastActivityAt) ?? now;
  const serverExpiry = finiteTimestamp(serverExpiresAt);
  const deadlines: Array<{ source: SessionDeadlineSource; at: number }> = [
    { source: 'idle', at: idleBase + Math.max(1, idleTimeoutMs) },
  ];
  if (serverExpiry !== undefined) deadlines.push({ source: 'server', at: serverExpiry });
  deadlines.sort((left, right) => left.at - right.at);
  const next = deadlines[0];
  const remainingMs = next.at - now;
  return {
    expired: remainingMs <= 0,
    source: next.source,
    remainingMs: Math.max(0, remainingMs),
    warning: remainingMs > 0 && remainingMs <= Math.max(0, warningWindowMs),
  };
}

const AUTH_ENDPOINTS_WITH_EXPECTED_401 = new Set([
  '/wallet/auth/session',
  '/wallet/auth/nonce',
  '/wallet/auth/logout',
  '/wallet/link',
]);

export function shouldInvalidateSessionForResponse(status: number, path: string): boolean {
  if (status !== 401) return false;
  const pathname = String(path || '').split('?', 1)[0];
  return !AUTH_ENDPOINTS_WITH_EXPECTED_401.has(pathname);
}

export function notifySessionInvalidated(path: string): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(
    new CustomEvent(AUTH_SESSION_INVALIDATED_EVENT, {
      detail: { reason: 'unauthorized', path },
    }),
  );
}
