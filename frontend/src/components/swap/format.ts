export const SLIPPAGE_OPTIONS_BPS = [50, 100, 150] as const;

export type SwapRiskTone = 'normal' | 'warn' | 'danger';

export function formatPercent(value?: string): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return value || '0%';
  return `${Math.abs(n).toFixed(4)}%`;
}

export function priceImpactTone(value?: string): SwapRiskTone {
  const n = Math.abs(Number(value ?? 0));
  if (!Number.isFinite(n)) return 'normal';
  if (n >= 3) return 'danger';
  if (n >= 1) return 'warn';
  return 'normal';
}

export function tokenRiskScoreTone(score?: number | null): SwapRiskTone {
  if (score == null || !Number.isFinite(score)) return 'normal';
  if (score < 60) return 'danger';
  if (score < 80) return 'warn';
  return 'normal';
}

export function formatSlippageBps(bps: number): string {
  return `${(bps / 100).toFixed(bps % 100 === 0 ? 0 : 1)}%`;
}

