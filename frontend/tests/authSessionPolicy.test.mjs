import assert from 'node:assert/strict';
import {
  AUTH_SESSION_INVALIDATED_EVENT,
  DEFAULT_IDLE_TIMEOUT_MS,
  evaluateSessionDeadline,
  notifySessionInvalidated,
  resolveIdleTimeoutMs,
  shouldInvalidateSessionForResponse,
} from '../src/lib/authSessionPolicy.ts';

const now = Date.parse('2026-09-02T12:00:00Z');

{
  const active = evaluateSessionDeadline({ now, lastActivityAt: now - 10_000 });
  assert.equal(active.expired, false);
  assert.equal(active.warning, false);
  assert.equal(active.source, 'idle');
}

{
  const warning = evaluateSessionDeadline({
    now,
    lastActivityAt: now - DEFAULT_IDLE_TIMEOUT_MS + 4 * 60_000,
  });
  assert.equal(warning.expired, false);
  assert.equal(warning.warning, true);
  assert.equal(warning.remainingMs, 4 * 60_000);
}

{
  const expired = evaluateSessionDeadline({
    now,
    lastActivityAt: now - DEFAULT_IDLE_TIMEOUT_MS,
  });
  assert.equal(expired.expired, true);
  assert.equal(expired.source, 'idle');
}

{
  const serverWins = evaluateSessionDeadline({
    now,
    lastActivityAt: now,
    serverExpiresAt: now + 2 * 60_000,
  });
  assert.equal(serverWins.source, 'server');
  assert.equal(serverWins.warning, true);
}

assert.equal(resolveIdleTimeoutMs(undefined), DEFAULT_IDLE_TIMEOUT_MS);
assert.equal(resolveIdleTimeoutMs('not-a-number'), DEFAULT_IDLE_TIMEOUT_MS);
assert.equal(resolveIdleTimeoutMs('-10'), DEFAULT_IDLE_TIMEOUT_MS);
assert.equal(resolveIdleTimeoutMs('30'), 30 * 60_000);
assert.equal(resolveIdleTimeoutMs('0.1'), 60_000, 'configured idle timeout is clamped to one minute');
assert.equal(resolveIdleTimeoutMs('9999'), 24 * 60 * 60_000, 'configured idle timeout is capped at one day');

assert.equal(shouldInvalidateSessionForResponse(401, '/wallet/portfolio'), true);
assert.equal(shouldInvalidateSessionForResponse(403, '/wallet/portfolio'), false);
assert.equal(shouldInvalidateSessionForResponse(401, '/wallet/auth/session'), false);
assert.equal(shouldInvalidateSessionForResponse(401, '/wallet/auth/session?refresh=1'), false);
assert.equal(shouldInvalidateSessionForResponse(401, '/wallet/link'), false);
assert.equal(shouldInvalidateSessionForResponse(401, '/wallet/link/other'), true);

{
  const invalidServerDeadline = evaluateSessionDeadline({
    now,
    lastActivityAt: now,
    serverExpiresAt: 'not-a-date',
  });
  assert.equal(invalidServerDeadline.source, 'idle');
}

{
  const expiredServerDeadline = evaluateSessionDeadline({
    now,
    lastActivityAt: now,
    serverExpiresAt: now - 1,
  });
  assert.equal(expiredServerDeadline.expired, true);
  assert.equal(expiredServerDeadline.source, 'server');
  assert.equal(expiredServerDeadline.remainingMs, 0);
}

{
  const exactWarningBoundary = evaluateSessionDeadline({
    now,
    lastActivityAt: now - DEFAULT_IDLE_TIMEOUT_MS + 5 * 60_000,
  });
  assert.equal(exactWarningBoundary.warning, true);
}

{
  const events = [];
  globalThis.CustomEvent = class CustomEvent {
    constructor(type, init) {
      this.type = type;
      this.detail = init?.detail;
    }
  };
  globalThis.window = { dispatchEvent: (event) => events.push(event) };
  notifySessionInvalidated('/wallet/portfolio');
  assert.equal(events.length, 1);
  assert.equal(events[0].type, AUTH_SESSION_INVALIDATED_EVENT);
  assert.deepEqual(events[0].detail, {
    reason: 'unauthorized',
    path: '/wallet/portfolio',
  });
}

console.log('authSessionPolicy: deadline and unauthorized-response cases passed');
