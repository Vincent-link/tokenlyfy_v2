export type Locale = 'zh' | 'en';

export const LOCALE_STORAGE_KEY = 'noa_locale';

export function normalizeLocale(raw?: string | null): Locale {
  if (typeof raw === 'string' && raw.trim().toLowerCase().startsWith('en')) {
    return 'en';
  }
  return 'zh';
}

export function readStoredLocale(): Locale {
  if (typeof window === 'undefined') return 'zh';
  try {
    const stored = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    if (stored) return normalizeLocale(stored);
  } catch {
    /* ignore storage failures */
  }
  return 'zh';
}

let currentLocale: Locale = readStoredLocale();
const listeners = new Set<() => void>();

export function syncDocumentLocale(locale: Locale): void {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = locale === 'en' ? 'en' : 'zh-CN';
  document.title =
    locale === 'en'
      ? 'Noa · Solana On-Chain Trading Assistant'
      : 'Noa · Solana 链上交易助手';
}

export function getLocale(): Locale {
  return currentLocale;
}

export function setLocale(next: Locale): void {
  const normalized = normalizeLocale(next);
  if (normalized === currentLocale) {
    syncDocumentLocale(normalized);
    return;
  }
  currentLocale = normalized;
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, normalized);
    } catch {
      /* ignore storage failures */
    }
  }
  syncDocumentLocale(normalized);
  for (const listener of listeners) {
    listener();
  }
}

export function toggleLocale(): Locale {
  const next: Locale = currentLocale === 'en' ? 'zh' : 'en';
  setLocale(next);
  return next;
}

export function subscribeLocale(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function pickText<T>(zh: T, en: T, locale: Locale = currentLocale): T {
  return locale === 'en' ? en : zh;
}

export function formatNumberLocale(locale: Locale = currentLocale): string {
  return locale === 'en' ? 'en-US' : 'zh-CN';
}

const DISCOVERY_RISK_EN_RULES: ReadonlyArray<[RegExp, (...args: string[]) => string]> = [
  [/^Jupiter verified 标签$/, () => 'Jupiter verified token'],
  [/^未通过 Jupiter verified 标记$/, () => 'Not Jupiter verified'],
  [/^增发权限已关闭$/, () => 'Mint authority revoked'],
  [/^仍保留增发权限$/, () => 'Mint authority still active'],
  [/^增发权限状态未知$/, () => 'Mint authority status unknown'],
  [/^冻结权限已关闭$/, () => 'Freeze authority revoked'],
  [/^仍保留冻结权限$/, () => 'Freeze authority still active'],
  [/^冻结权限状态未知$/, () => 'Freeze authority status unknown'],
  [/^头部持仓集中度很高（([\d.]+)%）$/, (_, pct) => `Very high top-holder concentration (${pct}%)`],
  [/^头部持仓集中度偏高（([\d.]+)%）$/, (_, pct) => `Elevated top-holder concentration (${pct}%)`],
  [/^头部持仓集中度较低（([\d.]+)%）$/, (_, pct) => `Low top-holder concentration (${pct}%)`],
  [/^缺少流动性数据$/, () => 'Missing liquidity data'],
  [/^流动性低于 5 万美元$/, () => 'Liquidity below $50K'],
  [/^流动性低于 25 万美元$/, () => 'Liquidity below $250K'],
  [/^流动性达到候选资产门槛$/, () => 'Liquidity meets candidate threshold'],
  [/^持币地址少于 100$/, () => 'Fewer than 100 holder addresses'],
  [/^持币地址少于 1,000$/, () => 'Fewer than 1,000 holder addresses'],
  [/^持币地址数量较充足$/, () => 'Broad holder distribution'],
  [/^自然交易活跃度很低$/, () => 'Very low organic trading activity'],
  [/^自然交易活跃度一般$/, () => 'Moderate organic trading activity'],
  [/^自然交易活跃度较高$/, () => 'Strong organic trading activity'],
  [/^首个流动池创建不足 24 小时$/, () => 'First pool created under 24h ago'],
  [/^首个流动池创建不足 7 天$/, () => 'First pool created under 7 days ago'],
  [/^已有约 (\d+) 天链上交易历史$/, (_, days) => `~${days} days of on-chain trading history`],
  [/^24h 交易量约 (\$[\d,]+(?:\.\d+)?)$/, (_, vol) => `24h volume ~${vol}`],
];

export function localizeDiscoveryRiskText(text: string, locale: Locale = currentLocale): string {
  if (locale !== 'en') return text;
  for (const [pattern, formatter] of DISCOVERY_RISK_EN_RULES) {
    const match = text.match(pattern);
    if (match) return formatter(...match);
  }
  return text;
}
