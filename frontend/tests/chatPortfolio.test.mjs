import assert from 'node:assert/strict';
import test from 'node:test';
import { chatPortfolioSummary, portfolioUsd } from '../src/lib/chatPortfolio.ts';
import { getPortfolioSwapDraft, portfolioSellAsset, SOL_MINT } from '../src/lib/portfolioSwapEntry.ts';

const PUMP_MINT = 'pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn';
const USDC_MINT = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';

test('holdings preserve exact quantities, distinguish mints and keep unpriced assets out of total', () => {
  const summary = chatPortfolioSummary({ ok: true, by_chain_tokens: {
    solana: [
      { kind: 'token', symbol: 'SAME', mint: 'mint-a', amount_human: '31.444585', usd_estimate: '11.03' },
      { kind: 'token', symbol: 'SAME', mint: 'mint-b', amount_human: '999', usd_estimate: null },
      { kind: 'native', symbol: 'SOL', amount_human: '0.000000001', usd_estimate: '0.00001' },
      { kind: 'token', symbol: 'EMPTY', amount_human: '0', usd_estimate: '0' },
    ],
    ethereum: [{ kind: 'native', symbol: 'ETH', amount_human: '1', usd_estimate: '999' }],
  }, by_chain_positions: { solana: [{ amount_human: '1', usd_estimate: '100' }] } });
  assert.equal(summary.rows.length, 3);
  assert.equal(new Set(summary.rows.map(r => r.id)).size, 3);
  assert.equal(summary.rows[0].amount_human, '0.000000001');
  assert.equal(summary.rows[1].amount_human, '31.444585');
  assert.ok(Math.abs(summary.totalUsd - 11.03001) < 1e-10);
  assert.equal(summary.unpricedCount, 1);
  assert.equal(summary.positionCount, 1);
  assert.equal(portfolioUsd(summary.rows[0].valueUsd), '< $0.01');
});

test('missing or invalid prices stay unknown, never turn into zero balances or a NaN total', () => {
  const summary = chatPortfolioSummary({ ok: true, by_chain_tokens: { 'solana:mainnet':
    [null, '', '-1', 'NaN', 'Infinity'].map((price, i) => ({
      kind: 'token', symbol: String(i), mint: String(i), amount_human: '10', usd_estimate: price,
    })) } });
  assert.equal(summary.rows.length, 5);
  assert.equal(summary.totalUsd, null);
  assert.equal(summary.unpricedCount, 5);
  assert.equal(portfolioUsd(summary.totalUsd), '暂未计价');
  assert.equal(portfolioUsd(0), '$0.00');
});

test('sell entries retain exact mints across supported Solana chain keys without choosing a quantity', () => {
  const token = { kind: 'token', symbol: ' same ', mint: PUMP_MINT, amount_human: '31.444585', usd_estimate: null };
  for (const chain of ['solana', 'solana:mainnet']) {
    assert.deepEqual(portfolioSellAsset(chain, token), { chain: 'solana', symbol: 'SAME', mint: PUMP_MINT });
    const summary = chatPortfolioSummary({ ok: true, by_chain_tokens: { [chain]: [
      token, { ...token, mint: USDC_MINT },
      { kind: 'native', symbol: 'SOL', amount_human: '0.5' },
    ] } });
    assert.deepEqual(summary.rows.map(row => row.sellAsset.mint), [SOL_MINT, PUMP_MINT, USDC_MINT]);
    for (const row of summary.rows) {
      assert.deepEqual(Object.keys(row.sellAsset).sort(), ['chain', 'mint', 'symbol']);
    }
  }
  for (const chain of ['ethereum', 'solana-unknown', 'solanaevil']) {
    assert.equal(portfolioSellAsset(chain, token), null);
  }
});

test('unknown identities, malformed mints and missing or zero balances cannot be sold from a portfolio entry', () => {
  const token = { kind: 'token', symbol: 'PUMP', mint: PUMP_MINT, amount_human: '10' };
  for (const patch of [
    { symbol: '' }, { symbol: 'UNKNOWN' }, { symbol: 'bad symbol' },
    { mint: null }, { mint: '' }, { mint: 'bad-mint' },
    { amount_human: '' }, { amount_human: undefined }, { amount_human: '0' },
    { amount_human: '-1' }, { amount_human: 'NaN' }, { amount_human: 'Infinity' },
    { symbol: 'SOL' }, { kind: 'native' },
  ]) assert.equal(portfolioSellAsset('solana', { ...token, ...patch }), null, JSON.stringify(patch));
  assert.deepEqual(portfolioSellAsset('solana', { kind: 'native', symbol: 'SOL', amount_human: '0.1' }), {
    chain: 'solana', symbol: 'SOL', mint: SOL_MINT,
  });
  const summary = chatPortfolioSummary({ ok: true, by_chain_tokens: { solana: [{ ...token, mint: null }] } });
  assert.equal(summary.rows.length, 1, 'a holding with unknown identity stays visible');
  assert.equal(summary.rows[0].sellAsset, null, 'but does not expose a sell action');
});

test('the portfolio exchange entry does not invent 0.1 SOL when the wallet cannot fund it', () => {
  const native = amount_human => ({ kind: 'native', symbol: 'SOL', amount_human });
  for (const tokens of [
    [], [native('0')], [native('0.009')], [native('0.01')], [native('0.012')],
    [native('')], [native('NaN')], [native('Infinity')],
    [{ kind: 'token', symbol: 'USDC', mint: USDC_MINT, amount_human: '100' }],
  ]) {
    const draft = getPortfolioSwapDraft({ solana: tokens });
    assert.match(draft.draftMessage, /选择付款资产、数量和接收资产/);
    assert.doesNotMatch(draft.draftMessage, /0\.1|用 .* SOL/);
    assert.deepEqual(draft.selected_assets, []);
  }
  for (const chain of ['solana', 'solana:mainnet']) {
    const draft = getPortfolioSwapDraft({ [chain]: [native('0.05')] });
    assert.equal(draft.draftMessage, '用 0.01 SOL 换 USDC');
    assert.deepEqual(draft.selected_assets, [{ chain: 'solana', symbol: 'SOL', mint: SOL_MINT }]);
  }
  assert.equal(getPortfolioSwapDraft({ solana: [native('100')] }).draftMessage, '用 1 SOL 换 USDC');
});
