import assert from 'node:assert/strict';
import {
  addressFromTradingUserId,
  getWalletSessionConnectionState,
} from '../src/lib/walletAuthStorage.ts';

const address = 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5';

assert.equal(addressFromTradingUserId(`addr_sol_${address}`), address);
assert.equal(
  getWalletSessionConnectionState(`addr_sol_${address}`, undefined, false),
  'disconnected',
);
assert.equal(
  getWalletSessionConnectionState(`addr_sol_${address}`, address, true),
  'connected',
);
assert.equal(
  getWalletSessionConnectionState(`addr_sol_${address}`, 'DifferentWalletAddress', true),
  'mismatch',
);

console.log('walletSessionState: 4 cases passed');
