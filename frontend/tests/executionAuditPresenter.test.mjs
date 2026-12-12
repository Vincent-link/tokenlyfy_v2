import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildOhlcvSparkline,
  formatBps,
  formatPoolAge,
  formatUsdCompact,
  isValidSolanaMint,
  sourceModeLabel,
  verdictPresentation,
} from '../src/lib/executionAuditPresenter.ts';

test('validates Solana Base58 mint format strictly', () => {
  assert.equal(isValidSolanaMint('DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263'), true);
  assert.equal(isValidSolanaMint('So11111111111111111111111111111111111111112'), true);
  assert.equal(isValidSolanaMint('0x1234567890abcdef1234567890abcdef12345678'), false);
  assert.equal(isValidSolanaMint('short'), false);
});

test('verdict presentation blocks signing advisory on block gate', () => {
  const pass = verdictPresentation('pass');
  assert.equal(pass.canProceedAdvisory, true);
  assert.equal(pass.tone, 'pass');

  const caution = verdictPresentation('caution');
  assert.equal(caution.canProceedAdvisory, true);
  assert.equal(caution.tone, 'caution');

  const block = verdictPresentation('block');
  assert.equal(block.canProceedAdvisory, false);
  assert.equal(block.tone, 'block');
});

test('formats USD, bps, pool age and source mode cleanly', () => {
  assert.equal(formatUsdCompact(2_450_000), '$2.45M');
  assert.equal(formatUsdCompact(9_200), '$9.2K');
  assert.equal(formatUsdCompact(null), '—');
  assert.equal(formatBps(612.4), '+612.4 bps');
  assert.equal(formatBps(-12.3), '-12.3 bps');
  assert.equal(formatPoolAge(4.2), '4.2h');
  assert.equal(formatPoolAge(72), '3.0d');
  assert.match(sourceModeLabel('live_coingecko'), /CoinGecko/);
});

test('builds deterministic SVG sparkline geometry from OHLCV candles', () => {
  const candles = [
    { timestamp: 1, open: 10, high: 11, low: 9, close: 10, volume_usd: 100 },
    { timestamp: 2, open: 10, high: 12, low: 10, close: 12, volume_usd: 150 },
    { timestamp: 3, open: 12, high: 12, low: 10, close: 11, volume_usd: 120 },
  ];
  const geom = buildOhlcvSparkline(candles, 300, 80, 10);
  assert.ok(geom);
  assert.equal(geom.minPrice, 10);
  assert.equal(geom.maxPrice, 12);
  assert.equal(geom.changePct, 10);
  assert.equal(geom.points.split(' ').length, 3);
  assert.equal(buildOhlcvSparkline([candles[0]]), null);
});
