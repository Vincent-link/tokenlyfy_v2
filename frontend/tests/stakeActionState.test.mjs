import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import {
  decideNativeStakeAction,
  inferNativeStakeStateFromEpochs,
  normalizeNativeStakeState,
} from '../src/lib/stakeActionState.ts';
import { nativeStakeActionsEnabled } from '../src/lib/nativeStakeFeature.ts';

test('native stake mutations are opt-in and disabled by default', () => {
  assert.equal(nativeStakeActionsEnabled(undefined), false);
  assert.equal(nativeStakeActionsEnabled('true'), false);
  assert.equal(nativeStakeActionsEnabled('0'), false);
  assert.equal(nativeStakeActionsEnabled('1'), true);
});

test('stake lifecycle states normalize without treating missing data as actionable', () => {
  assert.equal(normalizeNativeStakeState('Active'), 'active');
  assert.equal(normalizeNativeStakeState('Deactivating'), 'deactivating');
  assert.equal(normalizeNativeStakeState(''), 'unknown');
  assert.equal(normalizeNativeStakeState('unexpected'), 'unknown');
});

test('deprecated activation RPC falls back to delegation epochs', () => {
  assert.equal(inferNativeStakeStateFromEpochs({
    currentEpoch: 1038,
    activationEpoch: '941',
    deactivationEpoch: '983',
  }), 'inactive');
  assert.equal(inferNativeStakeStateFromEpochs({
    currentEpoch: 983,
    activationEpoch: '941',
    deactivationEpoch: '983',
  }), 'deactivating');
  assert.equal(inferNativeStakeStateFromEpochs({
    currentEpoch: 1038,
    activationEpoch: '1038',
    deactivationEpoch: '18446744073709551615',
  }), 'activating');
  assert.equal(inferNativeStakeStateFromEpochs({
    currentEpoch: 1038,
    activationEpoch: '1037',
    deactivationEpoch: '18446744073709551615',
  }), 'active');
});

test('active stake requires staker authority before offering deactivation', () => {
  const allowed = decideNativeStakeAction({
    state: 'active',
    canDeactivate: true,
    canWithdraw: true,
  });
  assert.equal(allowed.action, 'deactivate');
  assert.match(allowed.buttonLabel || '', /确认解除/);

  const blocked = decideNativeStakeAction({
    state: 'active',
    canDeactivate: false,
    canWithdraw: true,
  });
  assert.equal(blocked.action, null);
  assert.match(blocked.title, /无解除权限/);
});

test('inactive stake requires withdraw authority and deactivating stake cannot be repeated', () => {
  const withdraw = decideNativeStakeAction({
    state: 'inactive',
    canDeactivate: true,
    canWithdraw: true,
  });
  assert.equal(withdraw.action, 'withdraw');
  assert.match(withdraw.description, /全部可用 SOL/);

  const unauthorized = decideNativeStakeAction({
    state: 'inactive',
    canDeactivate: true,
    canWithdraw: false,
  });
  assert.equal(unauthorized.action, null);
  assert.match(unauthorized.title, /无提取权限/);

  const coolingDown = decideNativeStakeAction({
    state: 'deactivating',
    canDeactivate: true,
    canWithdraw: true,
  });
  assert.equal(coolingDown.action, null);
  assert.match(coolingDown.title, /正在解除/);
});

test('lockup and unknown RPC state fail closed', () => {
  assert.equal(decideNativeStakeAction({
    state: 'inactive',
    canDeactivate: true,
    canWithdraw: true,
    lockupInForce: true,
  }).action, null);

  assert.equal(decideNativeStakeAction({
    state: 'unknown',
    canDeactivate: true,
    canWithdraw: true,
  }).action, null);
});

test('transaction implementation verifies program, authority, expiry and wallet signature', async () => {
  const stakingSource = await readFile(
    new URL('../src/api/staking.ts', import.meta.url),
    'utf8',
  );
  const componentSource = await readFile(
    new URL('../src/components/StakePositionAction.tsx', import.meta.url),
    'utf8',
  );
  const portfolioSource = (await Promise.all(['../src/components/portfolio/PortfolioPositions.tsx', '../src/components/portfolio/format.ts'].map(path => readFile(new URL(path, import.meta.url), 'utf8')))).join('\n');


  assert.match(stakingSource, /account\.owner\.equals\(StakeProgram\.programId\)/);
  assert.match(stakingSource, /stakerAuthority === walletPubkey\.toBase58\(\)/);
  assert.match(stakingSource, /withdrawerAuthority === walletPubkey\.toBase58\(\)/);
  assert.match(stakingSource, /StakeProgram\.deactivate/);
  assert.match(stakingSource, /StakeProgram\.withdraw/);
  assert.match(stakingSource, /requestWalletSignature/);
  assert.match(stakingSource, /instructions\.length !== 1/);
  assert.match(stakingSource, /skipPreflight: false/);
  assert.match(stakingSource, /STAKE_TRANSACTION_TTL_MS/);
  assert.match(
    stakingSource,
    /return '质押操作暂时无法完成，请刷新链上状态后重试。'/,
    'unknown RPC errors must not be reflected into the UI',
  );
  assert.doesNotMatch(
    stakingSource,
    /return raw \|\| '质押操作失败/,
    'unknown RPC text must never cross the client presentation boundary',
  );
  assert.match(componentSource, /当前钱包账户与登录账户不一致/);
  assert.match(componentSource, /Noa 不持有私钥/);
  assert.match(portfolioSource, /<th>(?:操作|\{pick\('操作',\s*'Action'\)\})<\/th>/);
  assert.match(portfolioSource, /StakePositionAction/);
  assert.match(portfolioSource, /VITE_NATIVE_STAKE_ACTIONS_ENABLED/);
  assert.match(portfolioSource, /管理功能内测中/);
});
