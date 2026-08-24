import assert from 'node:assert/strict';
import { resolveChatSessionAfterAuth } from '../src/lib/chatSessionState.ts';

assert.deepEqual(
  resolveChatSessionAfterAuth({
    authReady: false,
    currentSessionId: 'session-1',
    storedSessionId: 'session-1',
  }),
  { action: 'wait', sessionId: 'session-1' },
);
assert.deepEqual(
  resolveChatSessionAfterAuth({
    authReady: true,
    userId: 'addr_sol_A',
    storedSessionId: 'session-1',
  }),
  { action: 'restore', sessionId: 'session-1' },
);
assert.deepEqual(
  resolveChatSessionAfterAuth({
    authReady: true,
    userId: 'addr_sol_B',
    previousUserId: 'addr_sol_A',
    currentSessionId: 'session-1',
    storedSessionId: 'session-1',
  }),
  { action: 'clear' },
);
assert.deepEqual(
  resolveChatSessionAfterAuth({ authReady: true, storedSessionId: 'session-1' }),
  { action: 'clear' },
);

console.log('chatSessionState: 4 cases passed');
