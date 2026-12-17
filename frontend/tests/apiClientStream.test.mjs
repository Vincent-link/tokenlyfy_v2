import assert from 'node:assert/strict';
import test from 'node:test';
import { setLocale } from '../src/i18n/index.ts';
import {
  ApiRequestAbortedError,
  apiGet,
  apiPost,
  apiPostNdjson,
  apiRequestAbortReason,
} from '../src/api/client.ts';

const encoder = new TextEncoder();

function hangingFetch(_url, init) {
  return new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(init.signal.reason), { once: true });
  });
}

test('NDJSON request reports a first-event timeout explicitly', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = hangingFetch;
  try {
    await assert.rejects(
      apiPostNdjson('/stream', {}, () => {}, {
        timeoutPolicy: { firstEventMs: 5, idleMs: 50, totalMs: 100 },
      }),
      (error) => apiRequestAbortReason(error) === 'first_event_timeout',
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('ordinary auth requests have an abortable timeout boundary', async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = hangingFetch;
  try {
    await assert.rejects(
      apiPost('/wallet/auth/nonce', {}, undefined, { timeoutMs: 5 }),
      (error) => apiRequestAbortReason(error) === 'request_timeout',
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('each parsed event resets idle timeout and a healthy stream completes', async (t) => {
  // Advance the protocol clock explicitly: real 5/8/10 ms timers can reorder
  // during cold Response initialization or a busy build, closing the mock early.
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode('{"type":"status","message":"one"}\n'));
      setTimeout(() => controller.enqueue(encoder.encode('{"type":"status","message":"heartbeat"}\n')), 5);
      setTimeout(() => {
        controller.enqueue(encoder.encode('{"type":"done"}\n'));
        controller.close();
      }, 10);
    },
  }), { status: 200 });
  const events = [];
  try {
    const request = apiPostNdjson('/stream', {}, (event) => events.push(event), {
      timeoutPolicy: { firstEventMs: 10, idleMs: 8, totalMs: 50 },
    });
    await new Promise(setImmediate);
    assert.deepEqual(events.map((event) => event.type), ['status']);
    t.mock.timers.tick(5);
    await new Promise(setImmediate);
    assert.deepEqual(events.map((event) => event.type), ['status', 'status']);
    t.mock.timers.tick(5);
    await request;
    assert.deepEqual(events.map((event) => event.type), ['status', 'status', 'done']);
  } finally {
    globalThis.fetch = originalFetch;
    t.mock.timers.reset();
  }
});

test('NDJSON request distinguishes idle, total and manual cancellation', async (t) => {
  const originalFetch = globalThis.fetch;
  await t.test('idle timeout after first event', async () => {
    globalThis.fetch = async () => new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode('{"type":"status","message":"started"}\n'));
      },
    }), { status: 200 });
    await assert.rejects(
      apiPostNdjson('/stream', {}, () => {}, {
        timeoutPolicy: { firstEventMs: 10, idleMs: 5, totalMs: 100 },
      }),
      (error) => apiRequestAbortReason(error) === 'idle_timeout',
    );
  });

  await t.test('absolute total timeout wins despite heartbeats', async () => {
    globalThis.fetch = async () => new Response(new ReadableStream({
      start(controller) {
        const id = setInterval(() => {
          controller.enqueue(encoder.encode('{"type":"status","message":"heartbeat"}\n'));
        }, 3);
        this.interval = id;
      },
      cancel() {
        clearInterval(this.interval);
      },
    }), { status: 200 });
    await assert.rejects(
      apiPostNdjson('/stream', {}, () => {}, {
        timeoutPolicy: { firstEventMs: 10, idleMs: 10, totalMs: 14 },
      }),
      (error) => apiRequestAbortReason(error) === 'total_timeout',
    );
  });

  await t.test('external abort is manual', async () => {
    globalThis.fetch = hangingFetch;
    const controller = new AbortController();
    const request = apiPostNdjson('/stream', {}, () => {}, {
      signal: controller.signal,
      timeoutPolicy: { firstEventMs: 100, idleMs: 100, totalMs: 100 },
    });
    controller.abort(new ApiRequestAbortedError('manual'));
    await assert.rejects(
      request,
      (error) => apiRequestAbortReason(error) === 'manual',
    );
  });

  await t.test('cancels stream reader when onEvent throws mid-stream', async () => {
    let cancelled = false;
    globalThis.fetch = async () => new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode('{"type":"error","error":"boom"}\n'));
      },
      cancel() {
        cancelled = true;
      },
    }), { status: 200 });
    await assert.rejects(
      apiPostNdjson('/stream', {}, (event) => {
        if (event.type === 'error') throw new Error(event.error);
      }, {
        timeoutPolicy: { firstEventMs: 100, idleMs: 100, totalMs: 100 },
      }),
      /boom/,
    );
    assert.equal(cancelled, true);
  });
  globalThis.fetch = originalFetch;
});

test('apiGet short-circuits already-aborted signals and normalizes string abort reasons', async () => {
  const originalFetch = globalThis.fetch;
  let fetchCalls = 0;
  let seenSignalReason;
  globalThis.fetch = (_url, init) => {
    fetchCalls += 1;
    return new Promise((_resolve, reject) => {
      init.signal.addEventListener('abort', () => {
        seenSignalReason = init.signal.reason;
        reject(init.signal.reason);
      }, { once: true });
    });
  };
  try {
    const preAborted = new AbortController();
    preAborted.abort('reset');
    await assert.rejects(
      apiGet('/wallet/activities', undefined, undefined, { signal: preAborted.signal }),
      (error) => apiRequestAbortReason(error) === 'manual',
    );
    assert.equal(fetchCalls, 0);

    const live = new AbortController();
    const request = apiGet('/wallet/activities', undefined, undefined, { signal: live.signal });
    live.abort('reset');
    await assert.rejects(
      request,
      (error) => apiRequestAbortReason(error) === 'manual',
    );
    assert.equal(fetchCalls, 1);
    assert.ok(seenSignalReason instanceof ApiRequestAbortedError);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test('apiGet sends Accept-Language from active locale, preserves caller override, and localizes abort messages', async () => {
  const originalFetch = globalThis.fetch;
  const seenHeaders = [];
  globalThis.fetch = async (_url, init) => {
    seenHeaders.push(init.headers);
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  };
  try {
    setLocale('zh');
    await apiGet('/health');
    assert.equal(seenHeaders[0]['Accept-Language'], 'zh');
    assert.equal(new ApiRequestAbortedError('manual').message, '请求已取消');

    setLocale('en');
    await apiGet('/health');
    assert.equal(seenHeaders[1]['Accept-Language'], 'en');
    assert.equal(new ApiRequestAbortedError('manual').message, 'Request cancelled');

    await apiGet('/health', undefined, { 'Accept-Language': 'zh-TW' });
    assert.equal(seenHeaders[2]['Accept-Language'], 'zh-TW');
  } finally {
    setLocale('zh');
    globalThis.fetch = originalFetch;
  }
});
