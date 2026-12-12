import assert from 'node:assert/strict';
import test from 'node:test';
import {
  buildPositionDisplayRows,
  formatPositionAmount,
  positionStatusLabel,
  summarizePositionRows,
} from '../src/lib/portfolioPositions.ts';

const STAKE_ACCOUNT = 'StakeAccount111111111111111111111111111111111';

test('stake rows identify SOL and the stake account instead of showing a generic position', () => {
  const rows = buildPositionDisplayRows({
    'solana:mainnet': [{
      kind: 'staking',
      account_address: STAKE_ACCOUNT,
      title: 'SOL',
      subtitle: 'Solana · 质押',
      amount_human: '0.012345678',
      usd_estimate: '1.23',
      status: 'Active',
      account_balance_raw: '125739669',
      staker_authority: 'Owner1111111111111111111111111111111111111',
      withdrawer_authority: 'Owner1111111111111111111111111111111111111',
      can_deactivate: true,
      can_withdraw: true,
    }],
  });

  assert.equal(rows.length, 1);
  assert.equal(rows[0].symbol, 'SOL');
  assert.equal(rows[0].amountLabel, '0.012345678 SOL');
  assert.equal(rows[0].accountAddress, STAKE_ACCOUNT);
  assert.match(rows[0].subtitle, /Solana · 质押 · 质押账户 StakeAcc\.\.\.111111/);
  assert.equal(rows[0].statusLabel, '生效中');
  assert.equal(rows[0].accountBalanceRaw, '125739669');
  assert.equal(rows[0].canDeactivate, true);
  assert.equal(rows[0].canWithdraw, true);
});

test('cached legacy positions remain distinguishable before the next wallet refresh', () => {
  const rows = buildPositionDisplayRows({
    'solana:mainnet': [
      { title: 'SOL', amount_human: '1' },
      { title: 'SOL', amount_human: '2' },
      { title: 'SOL', amount_human: '3' },
    ],
  });

  assert.match(rows[0].subtitle, /质押账户 #1$/);
  assert.match(rows[1].subtitle, /质押账户 #2$/);
  assert.match(rows[2].subtitle, /质押账户 #3$/);
  assert.equal(new Set(rows.map((row) => row.id)).size, 3);
});

test('position summary exposes exact assets, account count, amount, and USD total', () => {
  const rows = buildPositionDisplayRows({
    'solana:mainnet': [
      { title: 'SOL', amount_human: '0.01', usd_estimate: '1.00' },
      { title: 'SOL', amount_human: '0.02', usd_estimate: '2.00' },
      { title: 'mSOL', amount_human: '1.5', usd_estimate: '150.50' },
    ],
  });
  const summary = summarizePositionRows(rows);

  assert.equal(summary.accountCount, 3);
  assert.deepEqual(summary.assetTotals, [
    { symbol: 'SOL', amount: 0.03 },
    { symbol: 'MSOL', amount: 1.5 },
  ]);
  assert.equal(summary.totalUsd, 153.5);
  assert.equal(formatPositionAmount(summary.assetTotals[0].amount), '0.03');
});

test('unknown and transitional stake statuses use user-facing labels', () => {
  assert.equal(positionStatusLabel('Activating'), '激活中');
  assert.equal(positionStatusLabel('Deactivating'), '解除中');
  assert.equal(positionStatusLabel('Inactive'), '未委托 / 已解除');
  assert.equal(positionStatusLabel('custom'), 'custom');
  assert.equal(positionStatusLabel(), '未知');
});
