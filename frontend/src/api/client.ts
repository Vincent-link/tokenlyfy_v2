import { getLocale, pickText } from '../i18n/index.ts';
import {
  notifySessionInvalidated,
  shouldInvalidateSessionForResponse,
} from '../lib/authSessionPolicy.ts';

const viteEnv = import.meta.env ?? ({ DEV: false } as ImportMetaEnv);
const API_BASE = viteEnv.VITE_API_URL ?? (viteEnv.DEV ? '/api' : '');

export const DEFAULT_NDJSON_TIMEOUT_POLICY = Object.freeze({
  firstEventMs: 15_000,
  idleMs: 30_000,
  totalMs: 120_000,
});
export const DEFAULT_AUTH_REQUEST_TIMEOUT_MS = 15_000;

export type ApiRequestAbortReason =
  | 'manual'
  | 'request_timeout'
  | 'first_event_timeout'
  | 'idle_timeout'
  | 'total_timeout';

export class ApiRequestAbortedError extends Error {
  readonly reason: ApiRequestAbortReason;

  constructor(reason: ApiRequestAbortReason) {
    const messages: Record<ApiRequestAbortReason, string> = {
      manual: pickText('请求已取消', 'Request cancelled'),
      request_timeout: pickText(
        '服务响应超时，请重试',
        'Service response timed out. Please retry.',
      ),
      first_event_timeout: pickText(
        '等待服务开始响应超时',
        'Timed out waiting for response to start',
      ),
      idle_timeout: pickText(
        '服务长时间没有返回新进度',
        'No new progress received from service',
      ),
      total_timeout: pickText(
        '请求超过最长处理时间',
        'Request exceeded maximum processing time',
      ),
    };
    super(messages[reason]);
    this.name = 'ApiRequestAbortedError';
    this.reason = reason;
  }
}

export function apiRequestAbortReason(error: unknown): ApiRequestAbortReason | undefined {
  return error instanceof ApiRequestAbortedError ? error.reason : undefined;
}

export interface ApiErrorPayload {
  ok?: false;
  code?: string;
  error?: string;
  retryable?: boolean;
  details?: Record<string, unknown>;
  detail?: unknown;
}

/** 保留后端结构化错误，业务 UI 不再依赖解析中文字符串。 */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly retryable: boolean;
  readonly details?: Record<string, unknown>;

  constructor(status: number, payload: ApiErrorPayload) {
    super(payload.error || (typeof payload.detail === 'string' ? payload.detail : '') || `HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.code = payload.code;
    this.retryable = Boolean(payload.retryable);
    this.details = payload.details;
  }
}

async function responseError(res: Response, path: string): Promise<ApiError> {
  const payload = await res.json().catch(() => ({ detail: res.statusText })) as ApiErrorPayload;
  if (shouldInvalidateSessionForResponse(res.status, path)) {
    notifySessionInvalidated(path);
  }
  return new ApiError(res.status, payload);
}

function mergeHeaders(extra?: Record<string, string>): Record<string, string> {
  const hasAcceptLanguage =
    extra !== undefined &&
    Object.keys(extra).some((key) => key.toLowerCase() === 'accept-language');
  if (hasAcceptLanguage) {
    return { ...extra };
  }
  return {
    'Accept-Language': getLocale(),
    ...extra,
  };
}

function defaultRequestTimeout(path: string): number | undefined {
  return /^\/wallet\/(?:auth(?:\/|$)|link(?:\/|$))/.test(path)
    ? DEFAULT_AUTH_REQUEST_TIMEOUT_MS
    : undefined;
}

async function withRequestTimeout<T>(
  path: string,
  options: { signal?: AbortSignal; timeoutMs?: number } | undefined,
  operation: (signal?: AbortSignal) => Promise<T>,
): Promise<T> {
  const timeoutMs = options?.timeoutMs ?? defaultRequestTimeout(path);
  if (timeoutMs === undefined && !options?.signal) return operation(undefined);
  if (options?.signal?.aborted) {
    const reason = options.signal.reason;
    throw reason instanceof Error ? reason : new ApiRequestAbortedError('manual');
  }

  const controller = new AbortController();
  const handleExternalAbort = () => {
    if (!controller.signal.aborted) {
      const reason = options?.signal?.reason;
      controller.abort(
        reason instanceof Error ? reason : new ApiRequestAbortedError('manual'),
      );
    }
  };
  options?.signal?.addEventListener('abort', handleExternalAbort, { once: true });
  if (options?.signal?.aborted) handleExternalAbort();

  let timeoutId: ReturnType<typeof globalThis.setTimeout> | undefined;
  if (timeoutMs !== undefined) {
    timeoutId = globalThis.setTimeout(() => {
      if (!controller.signal.aborted) {
        controller.abort(new ApiRequestAbortedError('request_timeout'));
      }
    }, Math.max(1, timeoutMs));
  }
  let handleLocalAbort: (() => void) | undefined;
  const aborted = new Promise<never>((_resolve, reject) => {
    if (controller.signal.aborted) {
      reject(controller.signal.reason);
      return;
    }
    handleLocalAbort = () => reject(controller.signal.reason);
    controller.signal.addEventListener('abort', handleLocalAbort, { once: true });
  });
  void aborted.catch(() => undefined);
  const opPromise = operation(controller.signal);
  void opPromise.catch(() => undefined);
  try {
    return await Promise.race([opPromise, aborted]);
  } catch (error) {
    if (controller.signal.aborted) {
      const reason = controller.signal.reason;
      throw reason instanceof Error ? reason : new ApiRequestAbortedError('manual');
    }
    throw error;
  } finally {
    if (timeoutId !== undefined) globalThis.clearTimeout(timeoutId);
    if (handleLocalAbort) {
      controller.signal.removeEventListener('abort', handleLocalAbort);
    }
    options?.signal?.removeEventListener('abort', handleExternalAbort);
  }
}

export async function apiPostNdjson<TEvent = unknown>(
  path: string,
  body: object,
  onEvent: (event: TEvent) => void,
  options?: {
    extraHeaders?: Record<string, string>;
    signal?: AbortSignal;
    timeoutPolicy?: Partial<typeof DEFAULT_NDJSON_TIMEOUT_POLICY>;
  },
): Promise<void> {
  const url = `${API_BASE}${path}`;
  const policy = {
    ...DEFAULT_NDJSON_TIMEOUT_POLICY,
    ...options?.timeoutPolicy,
  };
  const requestController = new AbortController();
  let firstEventTimer: ReturnType<typeof globalThis.setTimeout> | undefined;
  let idleTimer: ReturnType<typeof globalThis.setTimeout> | undefined;
  let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
  let streamCompleted = false;

  const abortWith = (reason: ApiRequestAbortReason) => {
    if (!requestController.signal.aborted) {
      requestController.abort(new ApiRequestAbortedError(reason));
    }
  };
  const handleExternalAbort = () => abortWith('manual');
  options?.signal?.addEventListener('abort', handleExternalAbort, { once: true });
  if (options?.signal?.aborted) handleExternalAbort();

  const clearTimer = (timer: ReturnType<typeof globalThis.setTimeout> | undefined) => {
    if (timer !== undefined) globalThis.clearTimeout(timer);
  };
  const markEventReceived = () => {
    clearTimer(firstEventTimer);
    firstEventTimer = undefined;
    clearTimer(idleTimer);
    idleTimer = globalThis.setTimeout(() => abortWith('idle_timeout'), policy.idleMs);
  };
  const waitForRead = <T,>(promise: Promise<T>): Promise<T> => {
    if (requestController.signal.aborted) {
      void promise.catch(() => undefined);
      return Promise.reject(requestController.signal.reason);
    }
    return new Promise<T>((resolve, reject) => {
      const handleAbort = () => reject(requestController.signal.reason);
      requestController.signal.addEventListener('abort', handleAbort, { once: true });
      promise.then(
        (value) => {
          requestController.signal.removeEventListener('abort', handleAbort);
          resolve(value);
        },
        (error) => {
          requestController.signal.removeEventListener('abort', handleAbort);
          reject(error);
        },
      );
    });
  };

  firstEventTimer = globalThis.setTimeout(
    () => abortWith('first_event_timeout'),
    policy.firstEventMs,
  );
  const totalTimer = globalThis.setTimeout(() => abortWith('total_timeout'), policy.totalMs);

  try {
    const res = await waitForRead(fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/x-ndjson',
        ...mergeHeaders(options?.extraHeaders),
      },
      body: JSON.stringify(body),
      signal: requestController.signal,
    }));
    if (!res.ok) {
      throw await responseError(res, path);
    }
    if (!res.body) {
      throw new Error(
        pickText('浏览器未提供流式响应', 'Browser did not provide a streaming response'),
      );
    }

    reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    const emitLine = (line: string) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      if (requestController.signal.aborted) throw requestController.signal.reason;
      markEventReceived();
      onEvent(JSON.parse(trimmed) as TEvent);
    };
    while (true) {
      const { value, done } = await waitForRead(reader.read());
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) emitLine(line);
      if (done) {
        streamCompleted = true;
        break;
      }
    }
    if (buffer.trim()) emitLine(buffer);
  } catch (error) {
    if (requestController.signal.aborted) {
      const reason = requestController.signal.reason;
      throw reason instanceof ApiRequestAbortedError
        ? reason
        : new ApiRequestAbortedError('manual');
    }
    throw error;
  } finally {
    clearTimer(firstEventTimer);
    clearTimer(idleTimer);
    clearTimer(totalTimer);
    options?.signal?.removeEventListener('abort', handleExternalAbort);
    if (reader) {
      if (!streamCompleted) {
        const cancelReason = requestController.signal.aborted
          ? requestController.signal.reason
          : undefined;
        void reader.cancel(cancelReason).catch(() => undefined);
      }
      try {
        reader.releaseLock();
      } catch {
        /* reader may already be released after cancel */
      }
    }
  }
}

export async function apiPost<T = unknown>(
  path: string,
  body: object,
  extraHeaders?: Record<string, string>,
  options?: { signal?: AbortSignal; timeoutMs?: number },
): Promise<T> {
  const url = `${API_BASE}${path}`;
  return withRequestTimeout(path, options, async (signal) => {
    const res = await fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        ...mergeHeaders(extraHeaders),
      },
      body: JSON.stringify(body),
      signal,
    });
    if (!res.ok) {
      throw await responseError(res, path);
    }
    return res.json() as Promise<T>;
  });
}

export async function apiGet<T = unknown>(
  path: string,
  params?: Record<string, string | number>,
  extraHeaders?: Record<string, string>,
  options?: { signal?: AbortSignal; timeoutMs?: number },
): Promise<T> {
  const qs =
    params && Object.keys(params).length > 0
      ? `?${new URLSearchParams(
          Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)])),
        ).toString()}`
      : '';
  const url = `${API_BASE}${path}${qs}`;
  return withRequestTimeout(path, options, async (signal) => {
    const res = await fetch(url, {
      method: 'GET',
      credentials: 'include',
      headers: mergeHeaders(extraHeaders),
      signal,
    });
    if (!res.ok) {
      throw await responseError(res, path);
    }
    return res.json() as Promise<T>;
  });
}

export async function apiPatch<T = unknown>(
  path: string,
  body: object,
  extraHeaders?: Record<string, string>,
  options?: { signal?: AbortSignal; timeoutMs?: number },
): Promise<T> {
  const url = `${API_BASE}${path}`;
  return withRequestTimeout(path, options, async (signal) => {
    const res = await fetch(url, {
      method: 'PATCH',
      credentials: 'include',
      headers: {
        'Content-Type': 'application/json',
        ...mergeHeaders(extraHeaders),
      },
      body: JSON.stringify(body),
      signal,
    });
    if (!res.ok) {
      throw await responseError(res, path);
    }
    return res.json() as Promise<T>;
  });
}

export async function apiDelete<T = unknown>(
  path: string,
  extraHeaders?: Record<string, string>,
  options?: { signal?: AbortSignal; timeoutMs?: number },
): Promise<T> {
  const url = `${API_BASE}${path}`;
  return withRequestTimeout(path, options, async (signal) => {
    const res = await fetch(url, {
      method: 'DELETE',
      credentials: 'include',
      headers: mergeHeaders(extraHeaders),
      signal,
    });
    if (!res.ok) {
      throw await responseError(res, path);
    }
    return res.json() as Promise<T>;
  });
}
