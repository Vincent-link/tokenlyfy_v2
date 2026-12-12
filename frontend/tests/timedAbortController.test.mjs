import assert from 'node:assert/strict';
import {
  createTimedAbortController,
  deadlineState,
} from '../src/lib/timedAbortController.ts';

assert.deepEqual(deadlineState(1_000, 10_999, 10_000), {
  elapsedSeconds: 9,
  expired: false,
});
assert.deepEqual(deadlineState(1_000, 11_000, 10_000), {
  elapsedSeconds: 10,
  expired: true,
});
assert.deepEqual(deadlineState(1_000, 21_000, 10_000), {
  elapsedSeconds: 10,
  expired: true,
}, 'visible wait time must never exceed the hard deadline');

let timeoutCallbacks = 0;
const timed = createTimedAbortController(5, () => {
  timeoutCallbacks += 1;
});
await new Promise((resolve) => setTimeout(resolve, 15));
assert.equal(timed.controller.signal.aborted, true);
assert.equal(timed.didTimeout(), true);
assert.equal(timeoutCallbacks, 1, 'timeout callback must settle the owning UI state');
timed.clear();

const manual = createTimedAbortController(5, () => {
  timeoutCallbacks += 1;
});
manual.controller.abort();
await new Promise((resolve) => setTimeout(resolve, 15));
assert.equal(manual.controller.signal.aborted, true);
assert.equal(manual.didTimeout(), false, 'manual cancellation must not be reported as timeout');
assert.equal(timeoutCallbacks, 1, 'manual cancellation must not invoke the timeout callback');
manual.clear();

console.log('timedAbortController: timeout and manual-cancel cases passed');
