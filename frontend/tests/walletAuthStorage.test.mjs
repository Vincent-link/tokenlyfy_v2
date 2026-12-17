import assert from 'node:assert/strict';
import test from 'node:test';
import {
  addressFromTradingUserId,
  clearStoredTradingUserId,
  clearWeb3Auth,
  getStoredTradingUserId,
  resolveActiveWalletSession,
  setStoredTradingUserId,
} from '../src/lib/walletAuthStorage.ts';

const USER_KEY = 'tokenlyfy_trading_user_id';
const LEGACY_TOKEN_KEY = 'tokenlyfy_web3_auth_token';

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.has(key) ? values.get(key) : null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
    values,
  };
}

test('browser storage keeps only the non-sensitive user id', () => {
  const storage = memoryStorage();
  globalThis.localStorage = storage;

  setStoredTradingUserId('  addr_sol_wallet  ');

  assert.equal(getStoredTradingUserId(), 'addr_sol_wallet');
  assert.equal(storage.values.get(USER_KEY), '  addr_sol_wallet  ');
  assert.equal(storage.values.has(LEGACY_TOKEN_KEY), false);
});

test('logout cleanup removes both current identity and legacy bearer residue', () => {
  const storage = memoryStorage();
  globalThis.localStorage = storage;
  storage.setItem(USER_KEY, 'addr_sol_wallet');
  storage.setItem(LEGACY_TOKEN_KEY, 'legacy-secret-token');

  clearWeb3Auth();

  assert.equal(storage.values.has(USER_KEY), false);
  assert.equal(storage.values.has(LEGACY_TOKEN_KEY), false);
});

test('identity cleanup can be performed independently', () => {
  const storage = memoryStorage();
  globalThis.localStorage = storage;
  storage.setItem(USER_KEY, 'addr_sol_wallet');

  clearStoredTradingUserId();

  assert.equal(getStoredTradingUserId(), undefined);
});

test('storage privacy failures do not crash authentication cleanup', () => {
  globalThis.localStorage = {
    getItem() { throw new Error('storage blocked'); },
    setItem() { throw new Error('storage blocked'); },
    removeItem() { throw new Error('storage blocked'); },
  };

  assert.doesNotThrow(() => setStoredTradingUserId('addr_sol_wallet'));
  assert.equal(getStoredTradingUserId(), undefined);
  assert.doesNotThrow(() => clearWeb3Auth());
});

test('wallet address extraction accepts supported ids and rejects empty input', () => {
  assert.equal(addressFromTradingUserId('addr_sol_SolanaAddress'), 'SolanaAddress');
  assert.equal(addressFromTradingUserId('addr_evm_0xAbC'), '0xAbC');
  assert.equal(addressFromTradingUserId('  '), undefined);
  assert.equal(addressFromTradingUserId(undefined), undefined);
});

test('disconnected browser session preserves disconnected state even when Privy is signed in with another address', () => {
  const session = resolveActiveWalletSession({
    userId: 'addr_sol_PhantomWallet',
    browserAddress: undefined,
    browserConnected: false,
    browserWalletName: 'Phantom',
    embeddedAddress: 'PrivyWallet',
    embeddedAuthenticated: true,
    embeddedWalletName: 'Privy',
  });
  assert.deepEqual(session, {
    source: 'none',
    address: undefined,
    connected: false,
    walletName: undefined,
    connectionState: 'disconnected',
  });
});
