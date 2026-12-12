import assert from 'node:assert/strict';
import { ApiError, ApiRequestAbortedError, apiPost } from '../src/api/client.ts';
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
assert.doesNotMatch(
  walletLoginErrorMessage(
    new Error('未检测到 Phantom。请先安装 SENTINEL_PROVIDER_DETAIL'),
    'connect',
    'Phantom',
  ),
  /SENTINEL_PROVIDER_DETAIL/,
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
assert.equal(
  walletLoginErrorMessage(
    new Error('https://rpc.example.invalid/?api-key=SENTINEL provider exploded'),
    'verify',
    'Phantom',
  ),
  '登录服务暂时无法完成请求，请稍后重试。',
);
assert.doesNotMatch(
  walletLoginErrorMessage(new Error('SENTINEL_PROMPT_INJECTION'), 'connect', 'Phantom'),
  /SENTINEL_PROMPT_INJECTION/,
);

// Reproduce Vite's empty 502 when the local backend is stopped.
{
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response('', { status: 502, statusText: 'Bad Gateway' });
  try {
    await assert.rejects(apiPost('/wallet/auth/nonce', {}), (error) => {
      assert.ok(error instanceof ApiError);
      assert.match(walletLoginErrorMessage(error, 'challenge', 'Phantom'), /登录服务暂时不可用/);
      assert.doesNotMatch(walletLoginErrorMessage(error, 'challenge', 'Phantom'), /钱包状态|签名登录失败/);
      return true;
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
}
for (const phase of ['challenge', 'verify']) {
  assert.match(walletLoginErrorMessage(new ApiError(503, { error: 'SENTINEL_PRIVATE_DETAIL' }), phase), /登录服务暂时不可用/);
  assert.doesNotMatch(walletLoginErrorMessage(new ApiError(401, { error: 'SENTINEL_PRIVATE_DETAIL' }), phase), /SENTINEL/);
  assert.match(walletLoginErrorMessage(new ApiError(429, {}), phase), /过于频繁/);
  assert.match(walletLoginErrorMessage(new ApiRequestAbortedError('request_timeout'), phase), /登录服务响应超时/);
}

console.log('walletLoginFlow: passed');
