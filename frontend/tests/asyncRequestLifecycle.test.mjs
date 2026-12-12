import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createAsyncRequestLifecycle } from '../src/lib/asyncRequestLifecycle.ts';
import {
  claimAutoPreview,
  createAutoPreviewGate,
  resetAutoPreview,
} from '../src/lib/swapDraftState.ts';

function createFakeScheduler() {
  let now = 0;
  let nextTimerId = 0;
  const timers = new Map();
  const scheduler = {
    now: () => now,
    setTimeout(callback, delayMs) {
      nextTimerId += 1;
      timers.set(nextTimerId, { callback, at: now + delayMs });
      return nextTimerId;
    },
    clearTimeout(timer) {
      timers.delete(timer);
    },
  };
  return {
    scheduler,
    timerCount: () => timers.size,
    advanceBy(ms) {
      now += ms;
      while (true) {
        const due = [...timers.entries()]
          .filter(([, timer]) => timer.at <= now)
          .sort((a, b) => a[1].at - b[1].at || a[0] - b[0]);
        if (!due.length) break;
        const [id, timer] = due[0];
        timers.delete(id);
        timer.callback();
      }
    },
  };
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  let timeouts = 0;
  const request = lifecycle.begin('quote', 10_000, () => { timeouts += 1; });
  clock.advanceBy(9_999);
  assert.equal(request.isActive(), true);
  assert.equal(request.settle('succeeded'), true);
  clock.advanceBy(1);
  assert.equal(request.outcome(), 'succeeded');
  assert.equal(timeouts, 0, 'success just before the deadline wins exactly once');
  assert.equal(clock.timerCount(), 0);
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  let timeouts = 0;
  const request = lifecycle.begin('quote', 10_000, () => { timeouts += 1; });
  clock.advanceBy(10_000);
  assert.equal(request.signal.aborted, true);
  assert.equal(request.outcome(), 'timeout');
  assert.equal(timeouts, 1);
  assert.equal(request.settle('succeeded'), false, 'a late response cannot overwrite timeout');
  clock.advanceBy(20_000);
  assert.equal(timeouts, 1, 'timeout is idempotent after a suspended-tab clock jump');
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  let firstTimeouts = 0;
  let secondTimeouts = 0;
  const first = lifecycle.begin('quote', 100, () => { firstTimeouts += 1; });
  clock.advanceBy(50);
  const second = lifecycle.begin('quote', 100, () => { secondTimeouts += 1; });
  assert.equal(first.outcome(), 'superseded');
  assert.equal(first.signal.aborted, true);
  assert.equal(second.signal.aborted, false);
  assert.equal(first.abort(), false, 'a stale cancel cannot abort the newer request');
  assert.equal(first.settle('succeeded'), false, 'a stale success cannot publish');
  clock.advanceBy(50);
  assert.equal(firstTimeouts, 0, 'the old timer was cleared');
  assert.equal(second.isActive(), true);
  clock.advanceBy(50);
  assert.equal(secondTimeouts, 1);
  assert.equal(second.outcome(), 'timeout');
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  let timeouts = 0;
  const request = lifecycle.begin('prepare', 15_000, () => { timeouts += 1; });
  assert.equal(lifecycle.cancelActive('aborted'), true);
  assert.equal(request.outcome(), 'aborted');
  assert.equal(request.signal.aborted, true);
  clock.advanceBy(15_000);
  assert.equal(timeouts, 0, 'manual cancellation must stay ABORTED, never become TIMEOUT');
  assert.equal(lifecycle.active(), null);
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  let timedOutKind = null;
  const request = lifecycle.begin('prepare', 15_000, (timedOut) => {
    timedOutKind = timedOut.kind;
  });
  clock.advanceBy(15_000);
  assert.equal(timedOutKind, 'prepare');
  assert.equal(request.outcome(), 'timeout', 'a hanging prepare has a bounded TIMEOUT outcome');
  assert.equal(request.signal.aborted, true);
  assert.equal(request.settle('succeeded'), false, 'late prepare results cannot restore ready state');
}

{
  const clock = createFakeScheduler();
  const lifecycle = createAsyncRequestLifecycle(clock.scheduler);
  const gate = createAutoPreviewGate();
  assert.equal(claimAutoPreview(gate), true);
  const strictModeFirstSetup = lifecycle.begin('quote', 10_000);
  resetAutoPreview(gate);
  lifecycle.cancelActive('unmounted');
  assert.equal(strictModeFirstSetup.outcome(), 'unmounted');
  assert.equal(claimAutoPreview(gate), true, 'StrictMode cleanup re-opens the auto-preview gate');
  const strictModeSecondSetup = lifecycle.begin('quote', 10_000);
  assert.equal(strictModeSecondSetup.isActive(), true, 'StrictMode replay can start again after cleanup');
  assert.equal(strictModeSecondSetup.settle('succeeded'), true);
}

{
  const component = await readFile(
    new URL('../src/hooks/useSwapController.ts', import.meta.url),
    'utf8',
  );
  const swapApi = await readFile(new URL('../src/api/swap.ts', import.meta.url), 'utf8');
  assert.match(component, /beginVisibleRequest\('quote',\s*SWAP_QUOTE_REQUEST_TIMEOUT_MS/);
  assert.match(component, /beginVisibleRequest\('prepare',\s*SWAP_PREPARE_REQUEST_TIMEOUT_MS/);
  assert.match(component, /prepareSignedSwap\([\s\S]*?signal:\s*request\.signal,[\s\S]*?timeoutMs:\s*null/);
  assert.doesNotMatch(component, /quoteAbortRef|quoteRequestRef|quoteUiWatchdogFiredRef/);
  assert.match(
    component,
    /if \(!shouldChangeSwapDraftAmount\([^)]+\)\) return;[\s\S]*?requestLifecycleRef\.current\.active\(\)/,
    'same-value Max must return before it can cancel the active request',
  );
  assert.match(component, /setErrorCode\('PREPARE_TIMEOUT'\)/);
  assert.match(component, /setErrorCode\('PREPARE_ABORTED'\)/);
  assert.match(swapApi, /timeoutMs === undefined[\s\S]*?SWAP_PREPARE_REQUEST_TIMEOUT_MS/);
  assert.match(swapApi, /new SwapRequestError\('prepare',\s*failureCode \|\| 'ABORTED'\)/);
}

console.log('asyncRequestLifecycle: deadline, overlap, cancel and StrictMode cases passed');
