import assert from 'node:assert/strict';
import test from 'node:test';
import {
  isUnresolvedSwapStatus, recoverSwapTradeStatus, statusFromSwapIntent,
  loadSwapRecoveryStatus, persistSwapRecoveryStatus, swapRecoveryStorageKey,
  SwapExecutionPendingError,
} from '../src/lib/swapRecovery.ts';

const pending = { status: 'pending', stage: 'reconcile', request_id: 'order-1', amount: '5', input_symbol: 'USDC', output_symbol: 'JUP' };

test('only chain evidence is described as chain failure', () => {
  const submitted = statusFromSwapIntent(pending, { requestId: 'order-1', state: 'failed', errorCode: 'execution_failed' });
  assert.equal(submitted.error_code, 'TRADE_FAILED');
  assert.doesNotMatch(submitted.error, /链上交易已失败/);
  const chain = statusFromSwapIntent(pending, { requestId: 'order-1', state: 'failed', errorCode: 'chain_execution_failed' });
  assert.equal(chain.error_code, 'CHAIN_TRANSACTION_FAILED');
});

test('unknown stays pending and uses the original request for every recovery call', async () => {
  const calls = [];
  const result = await recoverSwapTradeStatus(pending, {
    getIntent: async (id) => { calls.push(['get', id]); return { ok: true, intent: { requestId: id, state: 'unknown', signature: 'sig' } }; },
    reconcileIntent: async (id) => { calls.push(['reconcile', id]); return { ok: true, intent: { requestId: id, state: 'unknown', signature: 'sig' } }; },
  });
  assert.deepEqual(calls, [['get', 'order-1'], ['reconcile', 'order-1']]);
  assert.equal(result.status, 'pending');
  assert.equal(result.error_code, 'EXECUTION_STATUS_UNKNOWN');
  assert.equal(isUnresolvedSwapStatus(result), true);
});

test('submitted expiry is a terminal non-fill, distinct from unsigned quote expiry', async () => {
  const status = await recoverSwapTradeStatus(pending, {
    getIntent: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'submitting' } }),
    reconcileIntent: async () => ({ ok: true, intent: {
      requestId: 'order-1', state: 'expired', errorCode: 'transaction_expired', signature: 'sig',
    } }),
  });
  assert.equal(status.status, 'failed');
  assert.equal(status.stage, 'confirm');
  assert.equal(status.error_code, 'TRANSACTION_EXPIRED');
  assert.match(status.error, /未找到成交记录/);
  assert.equal(isUnresolvedSwapStatus(status), false);
});

test('only a verified terminal intent unlocks recovery', async () => {
  for (const state of ['awaiting_signature', 'submitting', 'executing', 'submitted', 'unknown']) {
    assert.equal(isUnresolvedSwapStatus(statusFromSwapIntent(pending, { requestId: 'order-1', state })), true);
  }
  const success = await recoverSwapTradeStatus(pending, {
    getIntent: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'submitted', signature: 'sig' } }),
    reconcileIntent: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'confirmed', signature: 'sig' } }),
  });
  assert.equal(success.status, 'success');
  assert.equal(success.request_id, pending.request_id);
  assert.equal(isUnresolvedSwapStatus(success), false);
  assert.equal(statusFromSwapIntent(pending, { requestId: 'order-1', state: 'failed' }).status, 'failed');
  assert.equal(isUnresolvedSwapStatus({ status: 'failed', error_code: 'EXECUTION_STATUS_UNKNOWN' }), true);
  assert.equal(isUnresolvedSwapStatus({ status: 'failed', error_code: 'USER_REJECTED' }), false);
});

test('recovery rejects another intent and does not attempt reconciliation', async () => {
  let reconciles = 0;
  await assert.rejects(recoverSwapTradeStatus(pending, {
    getIntent: async () => ({ ok: true, intent: { requestId: 'other', state: 'unknown' } }),
    reconcileIntent: async () => { reconciles += 1; return { ok: false }; },
  }), /不匹配/);
  assert.equal(reconciles, 0);
  await assert.rejects(recoverSwapTradeStatus(pending, {
    getIntent: async () => { throw new Error('network unavailable'); },
    reconcileIntent: async () => ({ ok: false }),
  }), /network unavailable/);
  assert.equal(isUnresolvedSwapStatus(pending), true);
});

test('pending execution retains a structured request ID and survives reload without transaction bytes', () => {
  const error = new SwapExecutionPendingError('order-1', 'sig');
  assert.equal(error.requestId, 'order-1');
  const map = new Map();
  const storage = { getItem: (k) => map.get(k), setItem: (k, v) => map.set(k, v), removeItem: (k) => map.delete(k) };
  const key = swapRecoveryStorageKey('wallet-A', 'draft');
  persistSwapRecoveryStatus(storage, key, { ...pending, transaction: 'secret transaction bytes' });
  assert.equal(loadSwapRecoveryStatus(storage, key).request_id, 'order-1');
  assert.equal(map.get(key).includes('secret'), false);
  assert.equal(loadSwapRecoveryStatus(storage, swapRecoveryStorageKey('wallet-B', 'draft')), null);
  persistSwapRecoveryStatus(storage, key, { ...pending, status: 'success', signature: 'sig' });
  assert.equal(loadSwapRecoveryStatus(storage, key), null);
});

test('an interrupted quote/prepare without a request ID does not lock the session', () => {
  assert.equal(isUnresolvedSwapStatus({ status: 'pending', stage: 'prepare' }), false);
  assert.equal(isUnresolvedSwapStatus({ status: 'pending', stage: 'quote' }), false);
  assert.equal(isUnresolvedSwapStatus({ status: 'pending', stage: 'prepare', request_id: 'order-1' }), true);
  const awaiting = statusFromSwapIntent(pending, { requestId: 'order-1', state: 'awaiting_signature' });
  assert.equal(awaiting.stage, 'prepare');
  assert.match(awaiting.error, /尚未检测到提交/);
  const expired = statusFromSwapIntent(pending, { requestId: 'order-1', state: 'expired' });
  assert.equal(expired.error_code, 'ORDER_EXPIRED');
  assert.equal(expired.stage, 'prepare');
  assert.equal(isUnresolvedSwapStatus(expired), false);
});

test('an old receipt with identical trade terms cannot erase a newer pending request', () => {
  const map = new Map();
  const storage = { getItem: (k) => map.get(k), setItem: (k, v) => map.set(k, v), removeItem: (k) => map.delete(k) };
  const key = swapRecoveryStorageKey('wallet-A', 'same-terms');
  persistSwapRecoveryStatus(storage, key, { ...pending, request_id: 'new-order' });
  persistSwapRecoveryStatus(storage, key, { ...pending, request_id: 'old-order', status: 'success' });
  assert.equal(loadSwapRecoveryStatus(storage, key).request_id, 'new-order');
});
