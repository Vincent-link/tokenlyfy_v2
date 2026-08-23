import assert from 'node:assert/strict';
import {
  beginWalletConnection,
  waitForWalletAddress,
  waitForWalletRegistration,
  walletLoginErrorMessage,
  withCleanTimeout,
} from '../src/lib/walletLoginFlow.ts';

{
  const events = [];
  let resolveConnect;
  const adapter = {
    connected: false,
    connect() {
      events.push('connect');
      return new Promise((resolve) => {
        resolveConnect = resolve;
      });
    },
  };
  const clock = {
    setTimeout() { return 1; },
    clearTimeout() {},
  };
  const pending = beginWalletConnection(
    adapter,
    () => events.push('select'),
    20_000,
    'timeout',
    clock,
  );
  assert.deepEqual(events, ['select', 'connect'], 'select and connect must stay in the click task');
  resolveConnect();
  await pending;
}

{
  let clearedTimer = null;
  const clock = {
    setTimeout() { return 42; },
    clearTimeout(timerId) { clearedTimer = timerId; },
  };
  assert.equal(await withCleanTimeout(Promise.resolve('ok'), 100, 'timeout', clock), 'ok');
  assert.equal(clearedTimer, 42, 'resolved wallet requests must clear their timeout');
}

{
  let polls = 0;
  const wallet = { name: 'Phantom' };
  const found = await waitForWalletRegistration(
    () => (++polls >= 3 ? wallet : undefined),
    { timeoutMs: 500, pollMs: 50, sleep: async () => {} },
  );
  assert.equal(found, wallet, 'late Wallet Standard registration should be discovered');
}

{
  const missing = await waitForWalletRegistration(
    () => undefined,
    { timeoutMs: 100, pollMs: 25, sleep: async () => {} },
  );
  assert.equal(missing, undefined, 'missing wallet should finish discovery without hanging');
}

{
  let reads = 0;
  const address = await waitForWalletAddress(
    () => (++reads >= 4 ? 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5' : null),
    { timeoutMs: 500, pollMs: 50, sleep: async () => {} },
  );
  assert.equal(address, 'Ezvpc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9aZ5');
}

assert.match(
  walletLoginErrorMessage(new Error('WalletNotReadyError'), 'connect', 'Phantom'),
  /未检测到 Phantom/,
);
assert.equal(
  walletLoginErrorMessage(
    new Error('未检测到 Phantom。请先安装并启用钱包插件，解锁后刷新页面再试。'),
    'connect',
    'Phantom',
  ),
  '未检测到 Phantom。请先安装并启用钱包插件，解锁后刷新页面再试。',
);
assert.match(
  walletLoginErrorMessage(new Error('WalletWindowBlockedError'), 'connect', 'Phantom'),
  /浏览器拦截了 Phantom 弹窗/,
);
assert.match(
  walletLoginErrorMessage(new Error('User rejected the request'), 'sign', 'Phantom'),
  /已取消 Phantom/,
);
assert.match(
  walletLoginErrorMessage(new Error('Phantom 未返回钱包地址'), 'connect', 'Phantom'),
  /已响应，但没有返回账户地址/,
);
assert.match(
  walletLoginErrorMessage(new Error('timeout'), 'sign', 'Phantom'),
  /Phantom 响应超时/,
);

console.log('walletLoginFlow: 11 cases passed');
