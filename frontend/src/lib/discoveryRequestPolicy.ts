import type { Locale } from '../i18n/index.ts';

export const DISCOVERY_BROWSER_TIMEOUT_MS = 8_000;

type ErrorLike = {
  code?: unknown;
  message?: unknown;
  name?: unknown;
};

/** Convert discovery failures into concise, non-provider-specific recovery copy. */
export function friendlyDiscoveryError(
  reason: unknown,
  didTimeout = false,
  locale: Locale = 'zh',
): string {
  const isEn = locale === 'en';
  if (didTimeout) {
    return isEn
      ? 'Discovery service timed out. Please try again.'
      : '候选资产服务响应超时，请稍后重试。';
  }

  const value = reason && typeof reason === 'object' ? (reason as ErrorLike) : {};
  const code = typeof value.code === 'string' ? value.code : '';
  const message = typeof value.message === 'string' ? value.message.trim() : '';

  if (code === 'UPSTREAM_TIMEOUT') {
    return isEn
      ? 'Discovery service timed out. Please try again.'
      : '候选资产服务响应超时，请稍后重试。';
  }
  if (code === 'UPSTREAM_RATE_LIMITED' || code === 'RATE_LIMITED') {
    return isEn
      ? 'Jupiter is experiencing high traffic. Please retry shortly.'
      : 'Jupiter 当前请求较多，请稍后重试。';
  }
  if (!isEn && message && /[\u3400-\u9fff]/u.test(message)) {
    return message;
  }
  return isEn
    ? 'Unable to load candidate tokens. Please try again.'
    : '候选资产暂时无法加载，请稍后重试。';
}

