import assert from 'node:assert/strict';
import {
  canPrepareSwapQuote,
  canSignPreparedSwap,
  canDisplayCurrentSwapQuote,
  claimAutoPreview,
  createAutoPreviewGate,
  createSwapDraftState,
  resetAutoPreview,
  shouldChangeSwapDraftAmount,
  swapDraftReducer,
} from '../src/lib/swapDraftState.ts';

assert.equal(shouldChangeSwapDraftAmount('3', '3'), false);
assert.equal(shouldChangeSwapDraftAmount('3', '2.22'), true);

const autoPreviewGate = createAutoPreviewGate();
assert.equal(claimAutoPreview(autoPreviewGate), true);
assert.equal(claimAutoPreview(autoPreviewGate), false);
resetAutoPreview(autoPreviewGate);
assert.equal(
  claimAutoPreview(autoPreviewGate),
  true,
  'StrictMode cleanup must allow the replayed effect to restart auto-preview',
);

let state = createSwapDraftState('5');
state = swapDraftReducer(state, { type: 'quote_started', revision: 0 });
assert.equal(state.phase, 'quoting');
state = swapDraftReducer(state, { type: 'amount_changed', amount: '3.82' });
assert.deepEqual(state, { amount: '3.82', revision: 1, phase: 'idle' });
state = swapDraftReducer(state, { type: 'quote_succeeded', revision: 0 });
assert.equal(state.phase, 'idle', 'stale quote result must not change the new draft');
state = swapDraftReducer(state, { type: 'quote_started', revision: 1 });
state = swapDraftReducer(state, { type: 'quote_succeeded', revision: 1 });
assert.equal(state.phase, 'quoted');

assert.equal(canPrepareSwapQuote({
  phase: 'quoted',
  hasExecution: true,
  hasError: false,
  quoteExpired: false,
}), true);
assert.equal(canPrepareSwapQuote({
  phase: 'error',
  hasExecution: true,
  hasError: true,
  quoteExpired: false,
}), false, 'an old execution payload must not remain actionable after an error');
assert.equal(canPrepareSwapQuote({
  phase: 'quoted',
  hasExecution: true,
  hasError: false,
  quoteExpired: true,
}), false, 'an expired quote must be refreshed before prepare');

assert.equal(canSignPreparedSwap({
  phase: 'ready',
  hasPreparedOrder: true,
  hasError: false,
  preparedOrderExpired: false,
}), true);
assert.equal(canSignPreparedSwap({
  phase: 'error',
  hasPreparedOrder: true,
  hasError: true,
  preparedOrderExpired: false,
}), false, 'an old prepared order must not be signable after an error');
assert.equal(canSignPreparedSwap({
  phase: 'ready',
  hasPreparedOrder: true,
  hasError: false,
  preparedOrderExpired: true,
}), false, 'an expired prepared order must not be signed');

assert.equal(canDisplayCurrentSwapQuote({
  phase: 'quoted',
  hasPreview: true,
  hasError: false,
}), true);
assert.equal(canDisplayCurrentSwapQuote({
  phase: 'error',
  hasPreview: true,
  hasError: true,
}), false, 'a failed prepare must not render the previous quote as current');
assert.equal(canDisplayCurrentSwapQuote({
  phase: 'quoting',
  hasPreview: true,
  hasError: false,
}), false, 'a refresh must not combine old output with new draft terms');

console.log('swapDraftState: revision and stale-result cases passed');

let pending = swapDraftReducer(createSwapDraftState('5'), { type: 'awaiting_confirmation', revision: 0 });
for (const action of [
  { type: 'amount_changed', amount: '10' },
  { type: 'quote_started', revision: 0 },
  { type: 'quote_succeeded', revision: 0 },
  { type: 'prepare_started', revision: 0 },
  { type: 'sign_started', revision: 0 },
]) {
  assert.equal(swapDraftReducer(pending, action), pending, 'unresolved execution cannot become a new order');
}
assert.equal(swapDraftReducer(pending, { type: 'confirmed', revision: 0 }).phase, 'confirmed');
assert.equal(swapDraftReducer(pending, { type: 'failed', revision: 0 }).phase, 'error');
