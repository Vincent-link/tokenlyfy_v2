import assert from 'node:assert/strict';
import test from 'node:test';
import { startSwapStatusPolling } from '../src/lib/swapStatusPolling.ts';

const flush = async () => { await Promise.resolve(); await Promise.resolve(); };

test('polls automatically, serially, and stops at a terminal result', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let calls = 0;
  let finish;
  const stop = startSwapStatusPolling(() => {
    calls += 1;
    return new Promise(resolve => { finish = resolve; });
  });
  t.mock.timers.tick(1);
  assert.equal(calls, 1);
  t.mock.timers.tick(60_000);
  assert.equal(calls, 1, 'a slow request cannot overlap another poll');
  finish(true); await flush();
  t.mock.timers.tick(3_000);
  assert.equal(calls, 2);
  finish(false); await flush();
  t.mock.timers.tick(60_000);
  assert.equal(calls, 2);
  stop();
});

test('network failures retry with backoff, and unmount prevents later checks', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let calls = 0;
  const stop = startSwapStatusPolling(async () => { calls += 1; throw new Error('offline'); });
  t.mock.timers.tick(1); await flush();
  for (let i = 0; i < 9; i += 1) { t.mock.timers.tick(3_000); await flush(); }
  assert.equal(calls, 10);
  t.mock.timers.tick(3_000); await flush();
  assert.equal(calls, 10);
  t.mock.timers.tick(7_000); await flush();
  assert.equal(calls, 11);
  stop();
  t.mock.timers.tick(60_000); await flush();
  assert.equal(calls, 11);
});

test('a late response after cleanup cannot schedule a new poll', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let calls = 0;
  let finish;
  const stop = startSwapStatusPolling(() => { calls += 1; return new Promise(resolve => { finish = resolve; }); });
  t.mock.timers.tick(1);
  stop(); finish(true); await flush();
  t.mock.timers.tick(60_000);
  assert.equal(calls, 1);
});
