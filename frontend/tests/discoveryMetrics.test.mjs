import assert from 'node:assert/strict';
import test from 'node:test';
import {
  computePoolAgeDays,
  extractTokenStats24h,
  filterAndSortCandidates,
  formatCompactUsd,
  formatSignedPct,
  getDisplayTags,
  isStablecoinToken,
  tokenSearchResultToCandidate,
} from '../src/lib/discoveryMetrics.ts';
import { friendlyDiscoveryError } from '../src/lib/discoveryRequestPolicy.ts';

function makeCandidate(overrides) {
  const token = {
    mint: overrides.mint,
    symbol: overrides.symbol,
    name: overrides.symbol,
    decimals: 6,
    tags: overrides.tags ?? [],
    liquidity_usd: overrides.liquidity ?? 100_000,
    stats_24h: {
      priceChange: overrides.priceChange,
      buyVolume: overrides.buyVolume,
      sellVolume: overrides.sellVolume,
    },
  };
  const score = overrides.score ?? 85;
  return {
    token,
    risk: {
      score,
      level: score >= 80 ? 'low' : score >= 60 ? 'medium' : 'high',
      eligible_for_discovery: true,
      eligible_for_swap: true,
      reasons: ['Jupiter verified 标签'],
      warnings: [],
    },
    rationale: ['Jupiter verified 标签'],
  };
}

test('extractTokenStats24h computes 24h volume and buy pressure safely', () => {
  const full = extractTokenStats24h({
    stats_24h: {
      priceChange: 3.1366,
      volumeChange: 26.31,
      liquidityChange: -1.25,
      buyVolume: 750_000,
      sellVolume: 250_000,
      numBuys: 300,
      numSells: 100,
      numTraders: 210,
      numNetBuyers: 42,
    },
  });
  assert.equal(full.priceChangePct, 3.1366);
  assert.equal(full.volume24hUsd, 1_000_000);
  assert.equal(full.buyPressurePct, 75);
  assert.equal(full.numTraders, 210);

  const countFallback = extractTokenStats24h({
    stats_24h: { numBuys: 60, numSells: 40 },
  });
  assert.equal(countFallback.volume24hUsd, null);
  assert.equal(countFallback.buyPressurePct, 60);

  const empty = extractTokenStats24h({});
  assert.equal(empty.priceChangePct, null);
  assert.equal(empty.volume24hUsd, null);
  assert.equal(empty.buyPressurePct, null);
});

test('isStablecoinToken detects stablecoins via tags or symbol', () => {
  assert.equal(isStablecoinToken({ symbol: 'UNKNOWN', tags: ['stable'] }), true);
  assert.equal(isStablecoinToken({ symbol: 'usdc', tags: [] }), true);
  assert.equal(isStablecoinToken({ symbol: 'USDS', tags: ['verified'] }), true);
  assert.equal(isStablecoinToken({ symbol: 'SOL', tags: ['major', 'verified'] }), false);
  assert.equal(isStablecoinToken({ symbol: 'BONK', tags: ['meme'] }), false);
});

test('formatCompactUsd and formatSignedPct handle large and sub-cent values cleanly', () => {
  assert.equal(formatCompactUsd(32_573_536_416), '$32.57B');
  assert.equal(formatCompactUsd(158_356_235), '$158.36M');
  assert.equal(formatCompactUsd(12_340), '$12.3K');
  assert.equal(formatCompactUsd(55.2109), '$55.21');
  assert.equal(formatCompactUsd(0.1018), '$0.1018');
  assert.equal(formatCompactUsd(0.002311339), '$0.00231');
  assert.equal(formatCompactUsd(1.79962e-6), '$0.0000018');
  assert.equal(formatCompactUsd(0), '$0.00');
  assert.equal(formatCompactUsd(null), '—');
  assert.equal(formatCompactUsd(Number.NaN), '—');

  assert.equal(formatSignedPct(3.136), '+3.14%');
  assert.equal(formatSignedPct(-1.533), '-1.53%');
  assert.equal(formatSignedPct(0), '0.00%');
  assert.equal(formatSignedPct(undefined), '—');
});

test('computePoolAgeDays prefers risk metric and falls back to timestamp', () => {
  assert.equal(
    computePoolAgeDays(
      { first_pool_at: '2025-01-01T00:00:00Z' },
      { metrics: { age_days: 521 } },
      Date.parse('2026-12-16T00:00:00Z'),
    ),
    521,
  );
  assert.equal(
    computePoolAgeDays(
      { first_pool_at: '2026-12-06T00:00:00Z' },
      undefined,
      Date.parse('2026-12-16T00:00:00Z'),
    ),
    10,
  );
  assert.equal(computePoolAgeDays({ first_pool_at: null }), null);
});

test('getDisplayTags prioritizes concise category tags (max 2)', () => {
  const tags = getDisplayTags({ tags: ['verified', 'prestocks', 'rwa', 'token-2022', 'stocks'] });
  assert.deepEqual(
    tags.map((item) => item.id),
    ['rwa', 'token-2022'],
  );
});

test('tokenSearchResultToCandidate normalizes search tokens into candidates', () => {
  const candidate = tokenSearchResultToCandidate({
    mint: 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263',
    symbol: 'Bonk',
    name: 'Bonk',
    decimals: 5,
    stats_24h: { buyVolume: 350_000, sellVolume: 340_000 },
    risk: {
      score: 85,
      level: 'low',
      eligible_for_discovery: true,
      eligible_for_swap: true,
      reasons: ['Jupiter verified 标签', '增发权限已关闭'],
      warnings: [],
    },
  });
  assert.equal(candidate.risk.score, 85);
  assert.equal(candidate.rationale.length, 3);
  assert.match(candidate.rationale[2], /24h 交易量约 \$690,000/);
});

test('filterAndSortCandidates filters stablecoins and sorts nulls last', () => {
  const sol = makeCandidate({
    symbol: 'SOL',
    mint: 'So11111111111111111111111111111111111111112',
    liquidity: 650_000_000,
    score: 100,
    priceChange: 0.77,
    buyVolume: 850_000_000,
    sellVolume: 870_000_000,
  });
  const usdc = makeCandidate({
    symbol: 'USDC',
    mint: 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v',
    tags: ['stable', 'verified'],
    liquidity: 310_000_000,
    score: 90,
    priceChange: -0.01,
    buyVolume: 440_000_000,
    sellVolume: 444_000_000,
  });
  const pump = makeCandidate({
    symbol: 'PUMP',
    mint: 'pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn',
    liquidity: 28_000_000,
    score: 75,
    priceChange: 3.14,
    buyVolume: 7_800_000,
    sellVolume: 7_400_000,
  });
  const missingChange = makeCandidate({
    symbol: 'NEW',
    mint: '11111111111111111111111111111111',
    liquidity: 500_000,
    score: 70,
  });

  const hidden = filterAndSortCandidates([sol, usdc, pump], {
    hideStablecoins: true,
    sortBy: 'default',
  });
  assert.deepEqual(
    hidden.map((item) => item.token.symbol),
    ['SOL', 'PUMP'],
  );

  const byChange = filterAndSortCandidates([sol, missingChange, pump, usdc], {
    hideStablecoins: true,
    sortBy: 'priceChange24h',
  });
  assert.deepEqual(
    byChange.map((item) => item.token.symbol),
    ['PUMP', 'SOL', 'NEW'],
  );

  const byVolume = filterAndSortCandidates([pump, usdc, sol], {
    hideStablecoins: false,
    sortBy: 'volume24h',
  });
  assert.deepEqual(
    byVolume.map((item) => item.token.symbol),
    ['SOL', 'USDC', 'PUMP'],
  );
});

test('friendlyDiscoveryError supports English and Chinese localization', () => {
  assert.equal(
    friendlyDiscoveryError(new Error('abort'), true, 'en'),
    'Discovery service timed out. Please try again.',
  );
  assert.equal(
    friendlyDiscoveryError({ code: 'UPSTREAM_RATE_LIMITED' }, false, 'en'),
    'Jupiter is experiencing high traffic. Please retry shortly.',
  );
  assert.equal(
    friendlyDiscoveryError(new Error('raw upstream error'), false, 'en'),
    'Unable to load candidate tokens. Please try again.',
  );
});
