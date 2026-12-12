import assert from 'node:assert/strict';
import test from 'node:test';
import { buildPortfolioPnlPresentation } from '../src/lib/portfolioPnl.ts';

function analytics() {
  return {
    method: 'weighted_average', history_transaction_count: 10, history_complete: true,
    disclaimer: '',
    summary: {
      realized_pnl_usd: 20, unrealized_pnl_usd: 10,
      net_pnl_usd: 29.5, net_pnl_status: 'complete',
      known_cost_position_value_usd: 100, noa_assisted_position_value_usd: 50,
      external_position_value_usd: 50,
    },
    fees: {
      paid_sol: 0.005, priced_usd: 0.5, total_usd: 0.5,
      unknown_count: 0, unpriced_count: 0, unknown_basis_count: 0,
      paid_count: 4, disposal_pnl_usd: 0, coverage: 'complete',
    },
    closed_positions: [], tokens: [],
  };
}

test('loading and legacy responses do not invent zero fees or net profit', () => {
  assert.equal(buildPortfolioPnlPresentation(null).net.value, '同步中…');
  const old = analytics();
  delete old.fees;
  delete old.summary.net_pnl_usd;
  delete old.summary.net_pnl_status;
  delete old.closed_positions;
  const view = buildPortfolioPnlPresentation(old);
  assert.equal(view.fees.value, '待补齐');
  assert.equal(view.net.value, '待完善');
  assert.equal(view.net.tone, '');
  assert.match(view.net.detail, /网络费记录与历史价格/);
  assert.doesNotMatch(view.realized.detail, /清仓/);
});

test('gross realized profit uses ledger totals including fully closed assets', () => {
  const data = analytics();
  data.closed_positions = [
    { mint: 'token-a', symbol: 'A', realized_pnl_usd: 12 },
    { mint: 'token-b', symbol: 'B', realized_pnl_usd: 8 },
  ];
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.realized.value, '+$20.00');
  assert.equal(view.realized.tone, 'pnl-positive');
  assert.match(view.realized.detail, /含 2 种已清仓资产/);
  assert.equal(data.tokens.length, 0, '清仓收益不依赖当前持仓表');
});

test('complete net profit displays the backend result without client recomputation', () => {
  const data = analytics();
  data.fees.disposal_pnl_usd = 2;
  data.summary.net_pnl_usd = 31.5;
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.net.value, '+$31.50');
  assert.equal(view.net.tone, 'pnl-positive');
  assert.match(view.net.detail, /已同步范围/);
});

test('partial or unknown net values never appear as zero or a complete subtotal', () => {
  for (const status of ['partial', 'unknown', undefined]) {
    for (const value of [null, undefined, 0, 29.5]) {
      const data = analytics();
      data.summary.net_pnl_status = status;
      data.summary.net_pnl_usd = value;
      const view = buildPortfolioPnlPresentation(data);
      assert.equal(view.net.value, '待完善');
      assert.equal(view.net.tone, '');
      assert.match(view.net.detail, /历史成交价格或成本/);
    }
  }
});

test('net result distinguishes a known zero, a loss, and an invalid value', () => {
  const data = analytics();
  data.summary.net_pnl_usd = 0;
  assert.deepEqual(buildPortfolioPnlPresentation(data).net, {
    value: '$0.00', detail: '已同步范围 · 含已实现、未实现盈亏及网络费', tone: '',
  });
  data.summary.net_pnl_usd = -2.5;
  assert.equal(buildPortfolioPnlPresentation(data).net.value, '−$2.50');
  assert.equal(buildPortfolioPnlPresentation(data).net.tone, 'pnl-negative');
  for (const value of [null, undefined, NaN, Infinity]) {
    data.summary.net_pnl_usd = value;
    assert.equal(buildPortfolioPnlPresentation(data).net.value, '待完善');
  }
});

test('partial fees expose verified SOL and priced USD subtotals with missing record counts', () => {
  const data = analytics();
  data.fees = {
    ...data.fees, paid_sol: 0.000005001, priced_usd: 0.0006, total_usd: null,
    paid_count: 2, unknown_count: 3, unpriced_count: 1, coverage: 'partial',
  };
  data.summary.net_pnl_status = 'partial';
  data.summary.net_pnl_usd = null;
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.fees.value, '0.000005001 SOL');
  assert.match(view.fees.usd, /已折算小计 \$0\.0006 · 尚未完整/);
  assert.match(view.fees.detail, /2 笔已核实钱包支付/);
  assert.match(view.fees.detail, /3 笔费用金额待补齐/);
  assert.match(view.fees.detail, /1 笔缺费用发生时的 SOL 价格/);
  assert.match(view.net.detail, /网络费金额/);
  assert.match(view.net.detail, /费用发生时的 SOL 价格/);
  assert.equal(view.net.value, '待完善');
});

test('missing SOL cost basis explains why dollar fees alone cannot yield net profit', () => {
  const data = analytics();
  data.fees.unknown_basis_count = 2;
  data.fees.coverage = 'partial';
  data.summary.net_pnl_status = 'partial';
  data.summary.net_pnl_usd = null;
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.fees.usd, '网络费美元折算 $0.50');
  assert.doesNotMatch(view.fees.usd, /尚未完整|小计/);
  assert.match(view.net.detail, /支付费用所用 SOL 的成本/);
  assert.equal(view.net.value, '待完善');
});

test('sponsored fees do not become wallet costs when the server reports no payment', () => {
  const data = analytics();
  data.fees = { ...data.fees, paid_sol: 0, priced_usd: 0, total_usd: 0, paid_count: 0 };
  data.summary.net_pnl_usd = 30;
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.fees.value, '0 SOL');
  assert.match(view.fees.usd, /\$0\.00/);
  assert.match(view.fees.detail, /不含他人代付/);
  assert.equal(view.net.value, '+$30.00');
});

test('tiny nonzero fees and net losses remain visibly nonzero', () => {
  const data = analytics();
  data.fees.paid_sol = 0.000000001;
  data.fees.total_usd = 0.0000001;
  data.summary.net_pnl_usd = -0.0006;
  const view = buildPortfolioPnlPresentation(data);
  assert.equal(view.fees.value, '0.000000001 SOL');
  assert.match(view.fees.usd, /\$0\.0000001/);
  assert.equal(view.net.value, '−$0.0006');
});

test('incomplete history is visible when the net result is not complete', () => {
  const data = analytics();
  data.history_complete = false;
  data.summary.net_pnl_status = 'unknown';
  data.summary.net_pnl_usd = null;
  assert.match(buildPortfolioPnlPresentation(data).net.detail, /尚未同步的交易记录/);
});
