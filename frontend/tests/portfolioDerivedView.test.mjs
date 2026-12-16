import test from 'node:test';
import assert from 'node:assert/strict';
import { componentHarness } from './helpers/componentHarness.mjs';

const src = new URL('../src/', import.meta.url);
const localModules = [
  'components/portfolio/format.ts',
  'lib/nativeStakeFeature.ts',
  'lib/parsePortfolio.ts',
  'lib/portfolioActivities.ts',
  'lib/portfolioPnl.ts',
  'lib/portfolioPositions.ts',
].map((path) => new URL(path, src));

const browser = {
  setTimeout,
  clearTimeout,
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  document: {},
  crypto: {},
};

async function runDerive(overrides = {}) {
  const props = {
    byChain: {},
    byChainTokens: {},
    byChainPositions: {},
    activities: [],
    analytics: null,
    showDust: false,
    tokensExpanded: true,
    activitySourceFilter: 'all',
    activitiesExpanded: false,
    ...overrides,
  };
  const view = await componentHarness(
    new URL('lib/portfolioDerivedView.ts', src),
    'derivePortfolioView',
    {},
    props,
    browser,
    localModules,
  );
  try {
    return view.read();
  } finally {
    view.unmount();
  }
}

test('keeps small-only wallet holdings visible and preserves real total USD', async () => {
  const view = await runDerive({
    byChainTokens: {
      solana: [
        {
          kind: 'native',
          symbol: 'SOL',
          name: 'Solana',
          amount_human: '0',
          usd_estimate: null,
          mint: null,
        },
        {
          kind: 'token',
          symbol: 'ACT',
          name: 'Act I : The AI Prophecy',
          amount_human: '33.835752',
          usd_estimate: '0.31',
          mint: 'GJAFwWjJ3vnTsrQVabjBVK2TYB1YtRCQXRDfDgUnpump',
        },
      ],
    },
  });

  assert.equal(view.tokenTotalUsd, 0.31);
  assert.equal(view.hiddenTokenCount, 0);
  assert.deepEqual(
    Array.from(view.tokenRows, (row) => row.symbol),
    ['SOL', 'ACT'],
  );
});

test('folds dust rows when non-dust holdings exist without under-reporting total USD', async () => {
  const byChainTokens = {
    solana: [
      {
        kind: 'native',
        symbol: 'SOL',
        name: 'Solana',
        amount_human: '1',
        usd_estimate: '150.00',
        mint: null,
      },
      {
        kind: 'token',
        symbol: 'ACT',
        name: 'Act I',
        amount_human: '33.835752',
        usd_estimate: '0.31',
        mint: 'GJAFwWjJ3vnTsrQVabjBVK2TYB1YtRCQXRDfDgUnpump',
      },
    ],
  };

  const folded = await runDerive({ byChainTokens, showDust: false });
  assert.equal(folded.tokenTotalUsd, 150.31);
  assert.equal(folded.hiddenTokenCount, 1);
  assert.deepEqual(
    Array.from(folded.tokenRows, (row) => row.symbol),
    ['SOL'],
  );

  const expanded = await runDerive({ byChainTokens, showDust: true });
  assert.equal(expanded.tokenTotalUsd, 150.31);
  assert.equal(expanded.hiddenTokenCount, 0);
  assert.deepEqual(
    Array.from(expanded.tokenRows, (row) => row.symbol),
    ['SOL', 'ACT'],
  );
});

test('text fallback preserves small-only holdings and real total USD', async () => {
  const view = await runDerive({
    byChain: {
      solana: '[solana]\n原生: 0 SOL\n- 33.835752 ACT (~$0.31)',
    },
    showDust: false,
  });

  assert.equal(view.tokenTotalUsd, 0.31);
  assert.equal(view.hiddenTokenCount, 0);
  assert.deepEqual(
    Array.from(view.tokenRows, (row) => row.symbol),
    ['SOL', 'ACT'],
  );
});
