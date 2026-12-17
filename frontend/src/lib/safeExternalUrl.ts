export interface SafeExternalUrlOptions {
  requireHttps?: boolean;
}

/** Validate external href values to block javascript:, data:, vbscript:, and credentialed URLs. */
export function isSafeExternalUrl(
  rawHref: unknown,
  options?: SafeExternalUrlOptions,
): string | null {
  if (typeof rawHref !== 'string') return null;
  const trimmed = rawHref.trim();
  if (!trimmed || trimmed.startsWith('//')) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.username || parsed.password) return null;
    if (parsed.protocol === 'https:') return parsed.href;
    if (!options?.requireHttps && parsed.protocol === 'http:') return parsed.href;
    return null;
  } catch {
    return null;
  }
}
