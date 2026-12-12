import type { OhlcvCandle } from '../api/executionAudit.ts';

const SOLANA_MINT_RE = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;

export interface VerdictPresentation {
  badgeText: string;
  tone: 'pass' | 'caution' | 'block';
  headline: string;
  canProceedAdvisory: boolean;
}

export function isValidSolanaMint(value: string): boolean {
  return SOLANA_MINT_RE.test(value.trim());
}

export function verdictPresentation(verdict: 'pass' | 'caution' | 'block'): VerdictPresentation {
  if (verdict === 'pass') {
    return {
      badgeText: 'PASS · SAFE DEPTH',
      tone: 'pass',
      headline: 'Pre-trade execution quality passed deterministic CoinGecko liquidity & risk checks.',
      canProceedAdvisory: true,
    };
  }
  if (verdict === 'caution') {
    return {
      badgeText: 'CAUTION · REVIEW RISK',
      tone: 'caution',
      headline: 'Elevated long-tail volatility, concentration, or slippage detected — review warnings before signing.',
      canProceedAdvisory: true,
    };
  }
  return {
    badgeText: 'BLOCK · HARD RISK GATE',
    tone: 'block',
    headline: 'Execution blocked by deterministic pre-trade safety gate (thin liquidity, adverse quote, or security blocker).',
    canProceedAdvisory: false,
  };
}

export function formatUsdCompact(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) return `$${(value / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `$${(value / 1_000).toFixed(1)}K`;
  if (abs >= 1) return `$${value.toFixed(2)}`;
  if (abs >= 0.001) return `$${value.toFixed(5)}`;
  return `$${value.toExponential(3)}`;
}

export function formatBps(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(1)} bps`;
}

export function formatPct(value?: number | null, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${value.toFixed(digits)}%`;
}

export function formatPoolAge(hours?: number | null): string {
  if (hours == null || !Number.isFinite(hours)) return '—';
  if (hours < 24) return `${hours.toFixed(1)}h`;
  return `${(hours / 24).toFixed(1)}d`;
}

export function sourceModeLabel(mode: 'live_coingecko' | 'live_geckoterminal' | 'offline_replay'): string {
  if (mode === 'live_coingecko') return 'Live CoinGecko Pro Onchain API';
  if (mode === 'live_geckoterminal') return 'Live CoinGecko Onchain (GeckoTerminal)';
  return 'Deterministic Offline Replay';
}

export interface SparklineGeometry {
  points: string;
  minPrice: number;
  maxPrice: number;
  changePct: number | null;
}

export function buildOhlcvSparkline(
  candles: OhlcvCandle[],
  width = 320,
  height = 76,
  padding = 6,
): SparklineGeometry | null {
  if (!candles || candles.length < 2) return null;
  const closes = candles.map((c) => c.close).filter((v) => Number.isFinite(v) && v > 0);
  if (closes.length < 2) return null;

  const minPrice = Math.min(...closes);
  const maxPrice = Math.max(...closes);
  const span = maxPrice - minPrice;
  const usableW = Math.max(1, width - padding * 2);
  const usableH = Math.max(1, height - padding * 2);

  const coords = closes.map((price, idx) => {
    const x = padding + (idx / (closes.length - 1)) * usableW;
    const norm = span > 0 ? (price - minPrice) / span : 0.5;
    const y = padding + (1 - norm) * usableH;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const first = closes[0];
  const last = closes[closes.length - 1];
  const changePct = first > 0 ? ((last - first) / first) * 100 : null;

  return {
    points: coords.join(' '),
    minPrice,
    maxPrice,
    changePct: changePct != null ? Number(changePct.toFixed(2)) : null,
  };
}
