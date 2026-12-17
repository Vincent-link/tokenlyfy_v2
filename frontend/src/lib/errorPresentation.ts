import { getLocale, type Locale } from '../i18n/index.ts';

export interface ErrorPresentation {
  title: string;
  message: string;
  diagnostics?: string;
}

/**
 * Convert an unexpected render failure into copy that is safe to show to an
 * end user. Raw exceptions can contain provider URLs, local paths or response
 * fragments, so they are available only in an explicit development build.
 */
export function buildErrorPresentation(
  error: unknown,
  includeDiagnostics = false,
  locale: Locale = getLocale(),
): ErrorPresentation {
  let diagnostics: string | undefined;
  if (includeDiagnostics && error instanceof Error) {
    diagnostics = [error.message, error.stack].filter(Boolean).join('\n\n');
  }

  if (locale === 'en') {
    return {
      title: 'Page temporarily unavailable',
      message:
        'Your wallet and transactions are unaffected. Reload the page, or sign out and reconnect your wallet if this persists.',
      ...(diagnostics ? { diagnostics } : {}),
    };
  }

  return {
    title: '页面暂时无法显示',
    message: '你的钱包和交易不会因此自动发生变化。请重新加载页面；如果问题持续出现，请退出后重新连接钱包。',
    ...(diagnostics ? { diagnostics } : {}),
  };
}
