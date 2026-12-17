import assert from 'node:assert/strict';
import {
  addressFromTradingUserId,
  getWalletSessionConnectionState,
  resolveActiveWalletSession,
} from '../src/lib/walletAuthStorage.ts';

const address = 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5';
const embeddedAddress = '7n9v7gB2G9vQ1vX2y5mK3hP8sN4rT6wY9uC1eD2fG3hJ';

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

const embeddedActive = resolveActiveWalletSession({
  userId: `addr_sol_${embeddedAddress}`,
  browserAddress: address,
  browserConnected: true,
  browserWalletName: 'Phantom',
  embeddedAddress,
  embeddedAuthenticated: true,
  embeddedWalletName: 'Privy',
});
assert.deepEqual(embeddedActive, {
  source: 'embedded',
  address: embeddedAddress,
  connected: true,
  walletName: 'Privy',
  connectionState: 'connected',
});

const browserActive = resolveActiveWalletSession({
  userId: `addr_sol_${address}`,
  browserAddress: address,
  browserConnected: true,
  browserWalletName: 'Phantom',
  embeddedAddress: null,
  embeddedAuthenticated: false,
  embeddedWalletName: 'Privy',
});
assert.deepEqual(browserActive, {
  source: 'browser',
  address,
  connected: true,
  walletName: 'Phantom',
  connectionState: 'connected',
});

const disconnectedActive = resolveActiveWalletSession({
  userId: `addr_sol_${embeddedAddress}`,
  browserAddress: undefined,
  browserConnected: false,
  embeddedAddress,
  embeddedAuthenticated: false,
});
assert.deepEqual(disconnectedActive, {
  source: 'none',
  address: undefined,
  connected: false,
  walletName: undefined,
  connectionState: 'disconnected',
});

console.log('walletSessionState: 7 cases passed');
