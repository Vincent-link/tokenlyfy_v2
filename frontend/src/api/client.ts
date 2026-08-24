import { getStoredAuthToken } from '../lib/walletAuthStorage';

const API_BASE = import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? '/api' : '');

export function authHeaders(): Record<string, string> {
  const token = getStoredAuthToken();
  if (!token) return {};
  return { Authorization: `Bearer ${token}` };
}

function mergeHeaders(extra?: Record<string, string>): Record<string, string> {
  return { ...authHeaders(), ...extra };
}

export async function apiPostNdjson<TEvent = unknown>(
  path: string,
  body: object,
  onEvent: (event: TEvent) => void,
  options?: { extraHeaders?: Record<string, string>; signal?: AbortSignal },
): Promise<void> {
  const url = `${API_BASE}${path}`;
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/x-ndjson',
      ...mergeHeaders(options?.extraHeaders),
    },
    body: JSON.stringify(body),
    signal: options?.signal,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  if (!res.body) throw new Error('浏览器未提供流式响应');

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';
    for (const line of lines) {
      const trimmed = line.trim();
      if (trimmed) onEvent(JSON.parse(trimmed) as TEvent);
    }
    if (done) break;
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer) as TEvent);
}

export async function apiPost<T = unknown>(
  path: string,
  body: object,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const url = `${API_BASE}${path}`;
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...mergeHeaders(extraHeaders),
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  return res.json() as Promise<T>;
}

export async function apiGet<T = unknown>(
  path: string,
  params?: Record<string, string | number>,
  extraHeaders?: Record<string, string>,
  options?: { signal?: AbortSignal },
): Promise<T> {
  const qs =
    params && Object.keys(params).length > 0
      ? `?${new URLSearchParams(
          Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)])),
        ).toString()}`
      : '';
  const url = `${API_BASE}${path}${qs}`;
  const res = await fetch(url, {
    method: 'GET',
    credentials: 'include',
    headers: mergeHeaders(extraHeaders),
    signal: options?.signal,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  return res.json() as Promise<T>;
}

export async function apiPatch<T = unknown>(
  path: string,
  body: object,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: 'PATCH',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...mergeHeaders(extraHeaders),
    },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  return res.json() as Promise<T>;
}

export async function apiDelete<T = unknown>(
  path: string,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: mergeHeaders(extraHeaders),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  return res.json() as Promise<T>;
}
