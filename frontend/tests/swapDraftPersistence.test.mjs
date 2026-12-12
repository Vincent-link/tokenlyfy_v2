import assert from 'node:assert/strict';
import {
  loadSwapDraftAmount,
  persistSwapDraftAmount,
  swapDraftStorageKey,
} from '../src/lib/swapDraftPersistence.ts';

const values = new Map();
const storage = {
  getItem: (key) => values.get(key) ?? null,
  setItem: (key, value) => values.set(key, value),
  removeItem: (key) => values.delete(key),
};

const key = swapDraftStorageKey({
  sessionId: 'session-1',
  inputMint: 'input',
  outputMint: 'output',
  originalAmount: '5',
});
persistSwapDraftAmount(storage, key, '3.82');
assert.equal(loadSwapDraftAmount(storage, key, '5'), '3.82');

values.set(key, '-1');
assert.equal(loadSwapDraftAmount(storage, key, '5'), '5');

persistSwapDraftAmount(storage, key, null);
assert.equal(values.has(key), false);
console.log('swapDraftPersistence: restore and clear cases passed');

const { loadSwapDraftEdits, persistSwapDraftEdits } = await import('../src/lib/swapDraftPersistence.ts');
persistSwapDraftEdits(storage, key, { amount: '2.5', slippageBps: 150 });
assert.deepEqual(loadSwapDraftEdits(storage, key, { amount: '5', slippageBps: 50 }), { amount: '2.5', slippageBps: 150 });
values.set(`${key}:slippage`, '9999');
assert.equal(loadSwapDraftEdits(storage, key, { amount: '5', slippageBps: 50 }).slippageBps, 50);
persistSwapDraftEdits(storage, key, null);
assert.equal(values.has(`${key}:slippage`), false);
