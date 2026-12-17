import type { Locale } from '../i18n/index.ts';

export type RecommendedWalletId = 'phantom' | 'backpack' | 'solflare';

export interface RecommendedWallet {
  id: RecommendedWalletId;
  name: string;
  badge?: string;
  badgeEn?: string;
  description: string;
  descriptionEn: string;
  installUrl: string;
  domainLabel: string;
}

export interface ClientEnvironment {
  isMobile: boolean;
  browserLabel: 'Chrome' | 'Edge' | 'Brave' | 'Firefox' | 'Safari' | '当前浏览器';
  isDesktopSafari: boolean;
}

/**
 * Curated official Solana Wallet Standard wallets.
 * Links point directly to official download pages so users always receive the
 * right package for their browser or mobile OS without relying on brittle store IDs.
 */
export const RECOMMENDED_SOLANA_WALLETS: readonly RecommendedWallet[] = [
  {
    id: 'phantom',
    name: 'Phantom',
    badge: '推荐 · 新手友好',
    badgeEn: 'Recommended',
    description: '支持 Chrome / Brave / Firefox / Edge 扩展及 iOS / Android',
    descriptionEn: 'Chrome, Brave, Firefox, Edge extension & iOS / Android apps',
    installUrl: 'https://phantom.com/download',
    domainLabel: 'phantom.com',
  },
  {
    id: 'backpack',
    name: 'Backpack',
    description: '原生支持 Solana 与 Wallet Standard，适合进阶链上交互',
    descriptionEn: 'Native Solana & Wallet Standard support for active on-chain users',
    installUrl: 'https://backpack.app/downloads',
    domainLabel: 'backpack.app',
  },
  {
    id: 'solflare',
    name: 'Solflare',
    description: 'Solana 生态专用钱包，支持硬件钱包连接',
    descriptionEn: 'Dedicated Solana wallet with hardware wallet support',
    installUrl: 'https://solflare.com/download',
    domainLabel: 'solflare.com',
  },
] as const;

export const WALLET_INSTALL_STEPS: readonly { step: string; label: string; labelEn: string }[] = [
  { step: '1', label: '点击上方安装官方钱包', labelEn: 'Install an official wallet' },
  { step: '2', label: '创建或导入钱包并解锁', labelEn: 'Create or unlock wallet' },
  { step: '3', label: '返回本页刷新即可登录', labelEn: 'Refresh this page to sign in' },
] as const;

export function getWalletInstallCopy(wallet: RecommendedWallet, locale: Locale) {
  return {
    badge: locale === 'en' ? wallet.badgeEn : wallet.badge,
    description: locale === 'en' ? wallet.descriptionEn : wallet.description,
  };
}

export function detectClientEnvironment(
  userAgent?: string,
  hasBraveBrand = false,
): ClientEnvironment {
  const ua = (userAgent ?? '').trim();
  const isMobile = /Android|iPhone|iPad|iPod|Mobile|HarmonyOS/i.test(ua);

  let browserLabel: ClientEnvironment['browserLabel'] = '当前浏览器';
  if (hasBraveBrand || /Brave/i.test(ua)) {
    browserLabel = 'Brave';
  } else if (/EdgA?|Edge/i.test(ua)) {
    browserLabel = 'Edge';
  } else if (/Firefox|FxiOS/i.test(ua)) {
    browserLabel = 'Firefox';
  } else if (/Chrome|CriOS/i.test(ua)) {
    browserLabel = 'Chrome';
  } else if (/Safari/i.test(ua)) {
    browserLabel = 'Safari';
  }

  return {
    isMobile,
    browserLabel,
    isDesktopSafari: !isMobile && browserLabel === 'Safari',
  };
}

/**
 * Build Phantom's official Universal Link so mobile browsers on public HTTPS
 * origins can reopen the current page inside Phantom's in-app wallet browser.
 * Returns null on HTTP or localhost/loopback dev URLs where external apps cannot connect.
 */
export function buildPhantomBrowseUrl(currentUrl: string): string | null {
  try {
    const parsed = new URL(currentUrl);
    if (parsed.protocol !== 'https:') return null;
    const host = parsed.hostname.toLowerCase();
    if (
      host === 'localhost'
      || host === '127.0.0.1'
      || host === '::1'
      || host === '[::1]'
      || host.endsWith('.local')
    ) {
      return null;
    }
    return `https://phantom.app/ul/browse/${encodeURIComponent(parsed.href)}?ref=${encodeURIComponent(parsed.origin)}`;
  } catch {
    return null;
  }
}
