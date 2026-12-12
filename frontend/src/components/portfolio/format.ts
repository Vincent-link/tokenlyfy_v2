import {
  type PortfolioTokenRow,
  type WalletSyncStatus
} from '../../api/portfolio';
import { nativeStakeActionsEnabled } from '../../lib/nativeStakeFeature';

export const DUST_USD = 1;

export const COLLAPSED_TOKEN_ROWS = 5;

export const COLLAPSED_ACTIVITY_ROWS = 5;

export const ACTIVITIES_TIMEOUT_MS = 25_000;

export const NATIVE_STAKE_ACTIONS_ENABLED = nativeStakeActionsEnabled(
  (import.meta.env as unknown as Record<string, string | undefined>)[
  'VITE_NATIVE_STAKE_ACTIONS_ENABLED'
  ],
);

export function chainLabelFromKey(chainKey: string): string {
  if (chainKey.startsWith('solana')) return 'Solana';
  if (chainKey.includes('eip155:1')) return 'Ethereum';
  if (chainKey.includes('eip155:56')) return 'BSC';
  if (chainKey.includes('eip155:137')) return 'Polygon';
  return '链上';
}

export function parseUsdEstimate(s?: string | null): number | undefined {
  if (s == null || s === '') return undefined;
  const v = parseFloat(String(s).replace(/,/g, ''));
  return Number.isFinite(v) ? v : undefined;
}

export function sumUsdStructured(rows: PortfolioTokenRow[]): number {
  return rows.reduce((s, r) => s + (parseUsdEstimate(r.usd_estimate) ?? 0), 0);
}

export function solanaAddressFromUserId(userId?: string): string {
  if (!userId?.startsWith('addr_sol_')) return '';
  return userId.slice('addr_sol_'.length);
}

export function formatUsd(value: number): string {
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatSignedUsd(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${formatUsd(value)}`;
}

export function formatTokenPrice(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const digits = value >= 1 ? 2 : value >= 0.01 ? 4 : 8;
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: digits })}`;
}

export function sourceLabel(source?: string): string {
  if (source === 'noa_assisted') return 'Noa 辅助';
  if (source === 'external') return '外部操作';
  if (source === 'imported') return '外部转入';
  if (source === 'mixed') return '混合来源';
  return '待识别';
}

export function sourceClass(source?: string): string {
  return `portfolio-source-badge source-${source || 'unknown'}`;
}

export function formatAmount(value?: string | null, symbol?: string): string {
  if (!value) return '—';
  return symbol ? `${value} ${symbol}` : value;
}

export function shortAddress(address: string): string {
  if (address.length <= 16) return address;
  return `${address.slice(0, 8)}...${address.slice(-6)}`;
}

export function relativeSyncLabel(value: string | null): string {
  if (!value) return '尚未同步';
  const ts = Date.parse(value);
  if (!Number.isFinite(ts)) return value;
  const diff = Math.max(0, Date.now() - ts);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return '刚刚同步';
  if (minutes < 60) return `${minutes} 分钟前同步`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前同步`;
  return new Date(value).toLocaleString();
}

export function syncStatusLabel(status: WalletSyncStatus, fromCache: boolean): string {
  if (status === 'fresh') return '已更新';
  if (status === 'partial') return '部分数据已更新';
  if (status === 'error') return fromCache ? '同步失败，显示上次结果' : '同步失败';
  if (status === 'empty') return '暂无可同步数据';
  return '显示缓存';
}

export function formatActivityTime(iso?: string | null, blockTime?: number | null): string {
  if (iso) {
    const ts = Date.parse(iso);
    if (Number.isFinite(ts)) return new Date(ts).toLocaleString();
  }
  if (blockTime != null && Number.isFinite(blockTime)) {
    return new Date(blockTime * 1000).toLocaleString();
  }
  return '—';
}

export const ACTIVITY_TYPE_LABEL: Record<string, string> = {
  Swap: '兑换',
  Send: '转账',
  Stake: '质押',
  Failed: '失败',
  Transaction: '交易',
};

export const ACTIVITY_TYPE_ICON: Record<string, string> = {
  Swap: '↔',
  Send: '↑',
  Stake: '◇',
  Failed: '!',
  Transaction: '•',
};

export function activityTypeClass(type?: string): string {
  const normalized = String(type || 'transaction').trim().toLowerCase();
  return ['swap', 'send', 'stake', 'failed'].includes(normalized)
    ? normalized
    : 'transaction';
}

export interface TokenDisplayRow {
  id: string;
  chainKey: string;
  network: string;
  symbol: string;
  name: string;
  amount: string;
  usd?: number;
  logo?: string | null;
  mint?: string | null;
  kind: 'native' | 'token';
}
