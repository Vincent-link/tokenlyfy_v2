export type AsyncRequestKind = 'quote' | 'prepare';

export type AsyncRequestOutcome =
  | 'active'
  | 'succeeded'
  | 'failed'
  | 'timeout'
  | 'aborted'
  | 'superseded'
  | 'unmounted';

export interface RequestScheduler {
  now: () => number;
  setTimeout: (callback: () => void, delayMs: number) => unknown;
  clearTimeout: (timer: unknown) => void;
}

export interface AsyncRequestHandle {
  readonly id: number;
  readonly kind: AsyncRequestKind;
  readonly controller: AbortController;
  readonly signal: AbortSignal;
  readonly startedAtMs: number;
  readonly timeoutMs: number;
  isActive: () => boolean;
  outcome: () => AsyncRequestOutcome;
  settle: (outcome: 'succeeded' | 'failed') => boolean;
  abort: (outcome?: 'aborted' | 'superseded' | 'unmounted') => boolean;
}

export interface AsyncRequestLifecycle {
  begin: (
    kind: AsyncRequestKind,
    timeoutMs: number,
    onTimeout?: (request: AsyncRequestHandle) => void,
  ) => AsyncRequestHandle;
  active: () => AsyncRequestHandle | null;
  cancelActive: (outcome?: 'aborted' | 'superseded' | 'unmounted') => boolean;
}

const defaultScheduler: RequestScheduler = {
  now: () => Date.now(),
  setTimeout: (callback, delayMs) => globalThis.setTimeout(callback, delayMs),
  clearTimeout: (timer) => globalThis.clearTimeout(timer as ReturnType<typeof setTimeout>),
};

/**
 * Owns exactly one quote/prepare request for a transaction card.
 *
 * Every completion path goes through the same idempotent `finish` function. A
 * stale handle can therefore neither abort the current request nor publish a
 * late result after it has been superseded, cancelled, timed out or unmounted.
 */
export function createAsyncRequestLifecycle(
  scheduler: RequestScheduler = defaultScheduler,
): AsyncRequestLifecycle {
  let nextId = 0;
  let current: {
    handle: AsyncRequestHandle;
    timer: unknown;
    outcome: AsyncRequestOutcome;
  } | null = null;

  const finish = (
    requestId: number,
    outcome: Exclude<AsyncRequestOutcome, 'active'>,
    abort: boolean,
  ): boolean => {
    const request = current;
    if (!request || request.handle.id !== requestId || request.outcome !== 'active') {
      return false;
    }
    request.outcome = outcome;
    scheduler.clearTimeout(request.timer);
    current = null;
    if (abort && !request.handle.signal.aborted) {
      request.handle.controller.abort(outcome);
    }
    return true;
  };

  const begin: AsyncRequestLifecycle['begin'] = (kind, timeoutMs, onTimeout) => {
    if (current) {
      current.handle.abort('superseded');
    }

    const id = nextId + 1;
    nextId = id;
    const controller = new AbortController();
    const safeTimeoutMs = Math.max(1, timeoutMs);
    const startedAtMs = scheduler.now();
    let record: typeof current = null;

    const handle: AsyncRequestHandle = {
      id,
      kind,
      controller,
      signal: controller.signal,
      startedAtMs,
      timeoutMs: safeTimeoutMs,
      isActive: () => current === record && record?.outcome === 'active',
      outcome: () => record?.outcome ?? 'superseded',
      settle: (outcome) => finish(id, outcome, false),
      abort: (outcome = 'aborted') => finish(id, outcome, true),
    };

    const timer = scheduler.setTimeout(() => {
      if (!finish(id, 'timeout', true)) return;
      onTimeout?.(handle);
    }, safeTimeoutMs);
    record = { handle, timer, outcome: 'active' };
    current = record;
    return handle;
  };

  return {
    begin,
    active: () => current?.handle ?? null,
    cancelActive: (outcome = 'aborted') => current?.handle.abort(outcome) ?? false,
  };
}
