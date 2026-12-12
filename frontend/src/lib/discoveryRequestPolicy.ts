export const DISCOVERY_BROWSER_TIMEOUT_MS = 8_000;

type ErrorLike = {
  code?: unknown;
  message?: unknown;
  name?: unknown;
};

/** Convert discovery failures into concise, non-provider-specific recovery copy. */
export function friendlyDiscoveryError(reason: unknown, didTimeout = false): string {
  if (didTimeout) {
    return '候选资产服务响应超时，请稍后重试。';
  }

  const value = reason && typeof reason === 'object' ? reason as ErrorLike : {};
  const code = typeof value.code === 'string' ? value.code : '';
  const message = typeof value.message === 'string' ? value.message.trim() : '';

  if (code === 'UPSTREAM_TIMEOUT') {
    return '候选资产服务响应超时，请稍后重试。';
  }
  if (code === 'UPSTREAM_RATE_LIMITED' || code === 'RATE_LIMITED') {
    return 'Jupiter 当前请求较多，请稍后重试。';
  }
  if (message && /[\u3400-\u9fff]/u.test(message)) {
    return message;
  }
  return '候选资产暂时无法加载，请稍后重试。';
}

