import assert from 'node:assert/strict';
import test from 'node:test';
import { shouldContinuePortfolioEnrichment } from '../src/lib/portfolioEnrichment.ts';
import { buildPortfolioPnlPresentation } from '../src/lib/portfolioPnl.ts';

test('background repair stops for missing user cost and temporarily unavailable market quotes', () => {
  assert.equal(shouldContinuePortfolioEnrichment(null), false);
  assert.equal(shouldContinuePortfolioEnrichment({ history_complete: false }), true);
  const data = { history_complete: true, enrichment: { pending_fee_count: 0, pending_price_count: 0, unavailable_price_count: 42 } };
  assert.equal(shouldContinuePortfolioEnrichment(data), false);
  data.enrichment.pending_fee_count = 1;
  assert.equal(shouldContinuePortfolioEnrichment(data), true);
  data.enrichment.pending_fee_count = 0;
  data.enrichment.pending_price_count = 1;
  assert.equal(shouldContinuePortfolioEnrichment(data), true);
});

test('server-known net is explicitly partial while full net remains unavailable', () => {
  const data = { history_complete: true, summary: { realized_pnl_usd: 2, known_net_pnl_usd: 3.15,
    net_pnl_status: 'partial', net_pnl_usd: null }, fees: { paid_sol: .01, paid_count: 2,
    priced_usd: 1, total_usd: null, unknown_count: 0, unpriced_count: 1, unknown_basis_count: 1 } };
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.netLabel, '已知成本部分净盈亏');
  assert.equal(view.net.value, '+$3.15（部分）');
  assert.match(view.net.detail, /未知部分未计入/);
  assert.match(view.net.detail, /已知成本部分的网络费/);
});
