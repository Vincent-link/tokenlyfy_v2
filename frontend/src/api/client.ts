const API_BASE = import.meta.env.VITE_API_URL ?? (import.meta.env.DEV ? '/api' : '');

export async function apiPost<T = unknown>(
  path: string,
  body: object,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const url = `${API_BASE}${path}`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...extraHeaders,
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
    headers: extraHeaders ? { ...extraHeaders } : undefined,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error((err as { error?: string; detail?: unknown })?.error || JSON.stringify(err));
  }
  return res.json() as Promise<T>;
}
