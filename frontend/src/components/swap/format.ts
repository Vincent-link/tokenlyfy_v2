export const SLIPPAGE_OPTIONS_BPS = [50, 100, 150] as const;

export function formatPercent(value?: string): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return value || '0%';
  return `${Math.abs(n).toFixed(4)}%`;
}

export function formatSlippageBps(bps: number): string {
  return `${(bps / 100).toFixed(bps % 100 === 0 ? 0 : 1)}%`;
}

