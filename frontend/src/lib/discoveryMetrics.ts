import type { DiscoveryCandidate, TokenInfo, TokenRisk } from '../api/swap.ts';

export type DiscoveryInterval = '5m' | '1h' | '6h' | '24h';
export type DiscoverySortBy =
  | 'default'
  | 'priceChange24h'
  | 'volume24h'
  | 'liquidity'
  | 'riskScore';

export interface TokenStats24h {
  priceChangePct: number | null;
  volumeChangePct: number | null;
  liquidityChangePct: number | null;
  buyVolumeUsd: number | null;
  sellVolumeUsd: number | null;
  volume24hUsd: number | null;
  numBuys: number | null;
  numSells: number | null;
  numTraders: number | null;
  numNetBuyers: number | null;
  buyPressurePct: number | null;
}

export interface DisplayTag {
  id: string;
  labelZh: string;
  labelEn: string;
  tone: 'verified' | 'category' | 'warn';
}

const STABLECOIN_SYMBOLS = new Set([
  'USDC',
  'USDT',
  'PYUSD',
  'USDS',
  'USD1',
  'USDG',
  'USDE',
  'FDUSD',
  'DAI',
  'EURC',
  'USTC',
  'UXD',
  'CASH',
]);

function finiteNumber(value: unknown): number | null {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export function extractTokenStats24h(token: Pick<TokenInfo, 'stats_24h'>): TokenStats24h {
  const stats = token.stats_24h && typeof token.stats_24h === 'object' ? token.stats_24h : {};
  const priceChangePct = finiteNumber(stats.priceChange);
  const volumeChangePct = finiteNumber(stats.volumeChange);
  const liquidityChangePct = finiteNumber(stats.liquidityChange);
  const buyVolumeUsd = finiteNumber(stats.buyVolume);
  const sellVolumeUsd = finiteNumber(stats.sellVolume);
  const numBuys = finiteNumber(stats.numBuys);
  const numSells = finiteNumber(stats.numSells);
  const numTraders = finiteNumber(stats.numTraders);
  const numNetBuyers = finiteNumber(stats.numNetBuyers);

  const buyVol = buyVolumeUsd !== null && buyVolumeUsd > 0 ? buyVolumeUsd : 0;
  const sellVol = sellVolumeUsd !== null && sellVolumeUsd > 0 ? sellVolumeUsd : 0;
  const totalVol = buyVol + sellVol;
  const volume24hUsd = totalVol > 0 ? totalVol : null;

  let buyPressurePct: number | null = null;
  if (totalVol > 0) {
    buyPressurePct = Math.max(0, Math.min(100, (buyVol / totalVol) * 100));
  } else {
    const buys = numBuys !== null && numBuys > 0 ? numBuys : 0;
    const sells = numSells !== null && numSells > 0 ? numSells : 0;
    if (buys + sells > 0) {
      buyPressurePct = Math.max(0, Math.min(100, (buys / (buys + sells)) * 100));
    }
  }

  return {
    priceChangePct,
    volumeChangePct,
    liquidityChangePct,
    buyVolumeUsd,
    sellVolumeUsd,
    volume24hUsd,
    numBuys,
    numSells,
    numTraders,
    numNetBuyers,
    buyPressurePct,
  };
}

export function isStablecoinToken(token: Pick<TokenInfo, 'symbol' | 'tags'>): boolean {
  const tags = Array.isArray(token.tags) ? token.tags : [];
  if (
    tags.some((tag) => {
      const normalized = String(tag).trim().toLowerCase();
      return normalized === 'stable' || normalized === 'stablecoin';
    })
  ) {
    return true;
  }
  const symbol = (token.symbol || '').trim().toUpperCase();
  return STABLECOIN_SYMBOLS.has(symbol);
}

export function formatCompactUsd(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value < 0 ? '-' : '';
  const abs = Math.abs(value);
  if (abs === 0) return '$0.00';
  if (abs >= 1_000_000_000) return `${sign}$${(abs / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000) return `${sign}$${(abs / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `${sign}$${(abs / 1_000).toFixed(1)}K`;
  if (abs >= 1) return `${sign}$${abs.toFixed(2)}`;
  if (abs >= 0.01) return `${sign}$${abs.toFixed(4)}`;

  const decimals = Math.min(12, Math.max(4, Math.ceil(-Math.log10(abs)) + 2));
  const fixed = abs.toFixed(decimals);
  const trimmed = fixed.replace(/\.?0+$/, '');
  if (Number(trimmed) === 0) {
    return `${sign}$${abs.toExponential(2)}`;
  }
  return `${sign}$${trimmed}`;
}

export function formatSignedPct(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const prefix = value > 0 ? '+' : '';
  return `${prefix}${value.toFixed(2)}%`;
}

export function computePoolAgeDays(
  token: Pick<TokenInfo, 'first_pool_at'>,
  risk?: Pick<TokenRisk, 'metrics'>,
  nowMs = Date.now(),
): number | null {
  const metricAge = finiteNumber(risk?.metrics?.age_days);
  if (metricAge !== null && metricAge >= 0) {
    return Math.floor(metricAge);
  }
  if (!token.first_pool_at) return null;
  const parsedMs = Date.parse(token.first_pool_at);
  if (!Number.isFinite(parsedMs)) return null;
  return Math.max(0, Math.floor((nowMs - parsedMs) / 86_400_000));
}

export function getDisplayTags(token: Pick<TokenInfo, 'tags' | 'verified'>): DisplayTag[] {
  const raw = new Set((token.tags ?? []).map((tag) => String(tag).trim().toLowerCase()));
  const out: DisplayTag[] = [];

  if (raw.has('stable') || raw.has('stablecoin')) {
    out.push({ id: 'stable', labelZh: '稳定币', labelEn: 'Stable', tone: 'category' });
  }
  if (raw.has('rwa') || raw.has('stocks') || raw.has('pre-ipo')) {
    out.push({ id: 'rwa', labelZh: 'RWA/美股', labelEn: 'RWA', tone: 'category' });
  }
  if (raw.has('meme')) {
    out.push({ id: 'meme', labelZh: 'Meme', labelEn: 'Meme', tone: 'category' });
  }
  if (raw.has('defi')) {
    out.push({ id: 'defi', labelZh: 'DeFi', labelEn: 'DeFi', tone: 'category' });
  }
  if (raw.has('major')) {
    out.push({ id: 'major', labelZh: '主流资产', labelEn: 'Major', tone: 'verified' });
  }
  if (raw.has('token-2022')) {
    out.push({ id: 'token-2022', labelZh: 'Token-2022', labelEn: 'Token-2022', tone: 'warn' });
  }

  return out.slice(0, 2);
}

export function tokenSearchResultToCandidate(token: TokenInfo): DiscoveryCandidate {
  const risk: TokenRisk = token.risk ?? {
    score: 0,
    level: 'critical',
    eligible_for_discovery: false,
    eligible_for_swap: true,
    reasons: [],
    warnings: [],
    metrics: {},
  };
  const rationale = [...(risk.reasons ?? []).slice(0, 3)];
  const stats = extractTokenStats24h(token);
  if (stats.volume24hUsd !== null && stats.volume24hUsd > 0) {
    rationale.push(`24h 交易量约 $${Math.round(stats.volume24hUsd).toLocaleString('en-US')}`);
  }
  return {
    token,
    risk,
    rationale,
  };
}

function sortMetricValue(candidate: DiscoveryCandidate, sortBy: DiscoverySortBy): number | null {
  if (sortBy === 'priceChange24h') {
    return extractTokenStats24h(candidate.token).priceChangePct;
  }
  if (sortBy === 'volume24h') {
    return extractTokenStats24h(candidate.token).volume24hUsd;
  }
  if (sortBy === 'liquidity') {
    return finiteNumber(candidate.token.liquidity_usd);
  }
  if (sortBy === 'riskScore') {
    return finiteNumber(candidate.risk.score);
  }
  return null;
}

export function filterAndSortCandidates(
  items: DiscoveryCandidate[],
  options: { hideStablecoins: boolean; sortBy: DiscoverySortBy },
): DiscoveryCandidate[] {
  const filtered = options.hideStablecoins
    ? items.filter((item) => !isStablecoinToken(item.token))
    : [...items];

  if (options.sortBy === 'default') {
    return filtered;
  }

  return filtered
    .map((item, index) => ({
      item,
      index,
      metric: sortMetricValue(item, options.sortBy),
    }))
    .sort((a, b) => {
      if (a.metric === null && b.metric === null) return a.index - b.index;
      if (a.metric === null) return 1;
      if (b.metric === null) return -1;
      if (b.metric !== a.metric) return b.metric - a.metric;
      return a.index - b.index;
    })
    .map((entry) => entry.item);
}
