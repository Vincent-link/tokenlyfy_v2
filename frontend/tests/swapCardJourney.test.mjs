import assert from 'node:assert/strict';
import test from 'node:test';
import { componentHarness } from './helpers/componentHarness.mjs';
import * as draftState from '../src/lib/swapDraftState.ts';
import * as persistence from '../src/lib/swapDraftPersistence.ts';
import * as recovery from '../src/lib/swapRecovery.ts';
import * as polling from '../src/lib/swapStatusPolling.ts';
import * as timing from '../src/lib/timedAbortController.ts';
import * as lifecycle from '../src/lib/asyncRequestLifecycle.ts';
import * as errors from '../src/lib/swapErrorPolicy.ts';
import * as failure from '../src/lib/tradeStatusFailure.ts';
import * as submission from '../src/lib/swapSubmissionPolicy.ts';
import * as amountMath from '../src/lib/swapAmount.ts';
import * as walletStorage from '../src/lib/walletAuthStorage.ts';

class ApiError extends Error {
  constructor(code) { super(code); this.code = code; }
}
const usdc = { mint: 'usdc', symbol: 'USDC', decimals: 6 };
const jup = { mint: 'jup', symbol: 'JUP', decimals: 6 };
const sol = { mint: 'sol', symbol: 'SOL', decimals: 9 };
const quote = (amount) => ({ ok: true, input: { ...usdc, amount }, output: { ...jup, amount: '7' }, execution: { amount, inputMint: 'usdc', outputMint: 'jup' }, submission: { enabled: true } });
function storage() {
  const values = new Map();
  return { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: (key) => values.delete(key) };
}
async function card(overrides = {}, props = {}, sessionStorage = storage()) {
  const calls = [], statuses = [], edits = [];
  const api = {
    DEFAULT_SWAP_SLIPPAGE_BPS: 50, SWAP_PREPARE_REQUEST_TIMEOUT_MS: 1000, SWAP_QUOTE_REQUEST_TIMEOUT_MS: 1000, SWAP_QUOTE_TTL_MS: 20000,
    KNOWN_TOKENS_BY_SYMBOL: { USDC: usdc, JUP: jup, SOL: sol }, KNOWN_TOKENS_BY_MINT: { usdc, jup, sol },
    friendlySwapError: (error) => error.message, SwapRequestError: Error,
    previewSwapByTokens: async (amount, input, output, bps, options) => { calls.push({ amount, bps, options }); return quote(amount); },
    prepareSignedSwap: async (review) => ({ requestId: 'order-1', review, expiresAtMs: Date.now() + 45000 }),
    signAndExecutePreparedSwap: async () => { throw new Error('Test must explicitly provide a simulated signing outcome'); },
    ...overrides,
  };
  const browser = { sessionStorage, setInterval: () => 1, clearInterval: () => {}, setTimeout, clearTimeout };
  const imports = {
    '@solana/wallet-adapter-react': { useWallet: () => ({ connected: true, publicKey: { toBase58: () => 'wallet-A' }, wallet: { adapter: { name: 'Mock wallet' } } }) },
    '../api/chat': { postTradeStatus: async () => { throw new Error('Simulate unavailable status persistence'); } },
    '../api/swap': api,
    '../api/portfolio': { getWalletPortfolio: async () => ({ ok: true, by_chain_tokens: { solana: [{ mint: 'usdc', amount_human: '12' }] } }) },
    './AssetIdentity': { AssetIdentity: () => null },
    '../api/client': { ApiError },
    '../lib/walletAuthStorage': {
      addressFromTradingUserId: () => 'wallet-A',
      getStoredTradingUserId: () => 'addr_sol_wallet-A',
      getWalletSessionConnectionState: () => 'connected',
      resolveActiveWalletSession: walletStorage.resolveActiveWalletSession,
    },
    '../hooks/useSolanaWalletConnect': { useSolanaWalletConnect: () => ({ connecting: false }) },
    '../context/TradingContext': {
      useTradingContext: () => ({ userId: 'addr_sol_wallet-A' }),
      useAuthContext: () => ({ userId: 'addr_sol_wallet-A' }),
    },
    '../lib/swapDraftState': draftState,
    '../lib/swapDraftPersistence': persistence,
    '../lib/swapRecovery': recovery,
    '../lib/timedAbortController': timing,
    '../lib/tradeStatusFailure': failure,
    '../lib/swapErrorPolicy': errors,
    '../lib/swapSubmissionPolicy': submission,
    '../lib/swapAmount': amountMath,
    '../lib/asyncRequestLifecycle': lifecycle,
  };
  const harness = await componentHarness(new URL('../src/components/ChatSwapReviewCard.tsx', import.meta.url), 'ChatSwapReviewCard', imports, {
    amount: '10', inputSymbol: 'USDC', outputSymbol: 'JUP', inputMint: 'usdc', outputMint: 'jup', sessionId: 'session-1', autoPreview: true,
    onTradeStatus: (status) => statuses.push(status), onDraftChange: (draft) => edits.push(draft), ...props,
  }, browser, [
    '../src/hooks/useActiveSigningWallet.ts',
    '../src/hooks/useSwapController.ts',
    '../src/components/swap/SwapAmountField.tsx',
    '../src/components/swap/SwapReviewBody.tsx',
    '../src/components/swap/SwapQuoteDetails.tsx',
    '../src/components/swap/SwapReviewActions.tsx',
    '../src/components/swap/format.ts',
  ].map((file) => new URL(file, import.meta.url)));
  return { ...harness, calls, statuses, edits, sessionStorage };
}

test('editing an expanded quote or using max retains a reachable quote button and current slippage', async () => {
  const view = await card();
  try {
    assert.ok(view.button('准备交易'));
    await view.act(() => view.find((node) => node.type === 'input').props.onChange({ target: { value: '5' } }));
    assert.equal(view.button('准备交易'), undefined);
    assert.equal(view.button('获取新报价').props.disabled, false);
    await view.act(() => view.button('获取新报价').props.onClick());
    assert.equal(view.calls.at(-1).amount, '5');
    await view.act(() => view.button('1.5%').props.onClick());
    assert.equal(view.calls.at(-1).bps, 150);
    await view.act(() => view.button('最大').props.onClick());
    assert.ok(view.button('获取新报价'));
    await view.act(() => view.button('获取新报价').props.onClick());
    assert.equal(view.calls.at(-1).amount, '12');
    assert.equal(view.calls.at(-1).bps, 150);
  } finally { view.unmount(); }
});

test('native review separates fees and returned rent, and max reserves up-front costs', async () => {
  const view = await card({ previewSwapByTokens: async (amount) => ({
    ...quote(amount), input: { ...sol, amount }, inputBalance: { available: '0.02' },
    costs: { networkFeeLamports: 5200, accountRentLamports: 1488440, refundableRentLamports: 1488440, existingWrappedSolLamports: 1000, requiredSolLamports: 11493640 },
    risk: { score: 90, warnings: [] },
  }) }, { inputSymbol: 'SOL', inputMint: 'sol' });
  try {
    assert.match(view.text(), /交易检查.*已通过链上模拟/);
    assert.match(view.text(), /代币技术检查.*90/);
    assert.match(view.text(), /创建账户需预留.*0.00148844 SOL/);
    assert.match(view.text(), /交易后退回租金.*0.00148844 SOL/);
    assert.match(view.text(), /另转回已有 WSOL.*不计入兑换到账/);
    await view.act(() => view.button('预留费用后最大').props.onClick());
    assert.equal(view.find((node) => node.type === 'input').props.value, '0.01850636');
    assert.equal(view.button('准备交易'), undefined, 'changing amount invalidates reviewed transaction');
  } finally { view.unmount(); }
});

test('refilling SOL and rechecking actually reruns the wallet-aware quote preflight', async () => {
  let attempts = 0;
  const view = await card({ previewSwapByTokens: async (amount) => {
    if (++attempts === 1) throw new ApiError('INSUFFICIENT_NATIVE_FEE');
    return quote(amount);
  } });
  try {
    assert.ok(view.button('重新检测余额并报价'));
    await view.act(() => view.button('重新检测余额并报价').props.onClick());
    assert.equal(attempts, 2);
    assert.equal(view.button('准备交易').props.disabled, false);
  } finally { view.unmount(); }
});

test('unknown execution remains pending across reload even when all chat status writes fail', async () => {
  const view = await card({ signAndExecutePreparedSwap: async () => { throw new recovery.SwapExecutionPendingError('order-1'); } });
  try {
    await view.act(() => view.button('准备交易').props.onClick());
    await view.act(() => view.button('唤起 Mock wallet 签名').props.onClick());
    assert.equal(view.statuses.at(-1).status, 'pending');
    assert.equal(view.statuses.at(-1).request_id, 'order-1');
    assert.equal(view.statuses.at(-1).stage, 'reconcile');
    assert.equal(view.button('获取新报价'), undefined);
    assert.equal(view.find((node) => node.type === 'input').props.disabled, true);
    const restored = await card({}, { readOnly: true }, view.sessionStorage);
    try {
      assert.equal(restored.calls.length, 0);
      assert.equal(restored.statuses.at(-1).request_id, 'order-1');
      assert.equal(restored.button('重新获取报价').props.disabled, true);
    } finally { restored.unmount(); }
  } finally { view.unmount(); }
});

test('history restores the last edited amount and slippage through onDraftChange', async () => {
  const view = await card();
  await view.act(() => view.button('1.5%').props.onClick());
  await view.act(() => view.find((node) => node.type === 'input').props.onChange({ target: { value: '2.5' } }));
  view.unmount();
  const restored = await card({}, { readOnly: true }, view.sessionStorage);
  try {
    assert.equal(restored.calls.length, 0);
    assert.equal(restored.edits.at(-1).amount, '2.5');
    assert.equal(restored.edits.at(-1).slippageBps, 150);
    assert.match(restored.text(), /2.5 USDC/);
  } finally { restored.unmount(); }
});

test('invalidation aborts a quote, rejects a late result, and permits a fresh quote when cleared', async () => {
  let resolveQuote, quoteSignal;
  const view = await card({ previewSwapByTokens: (amount, input, output, bps, { signal }) => {
    quoteSignal = signal;
    return new Promise((resolve) => { resolveQuote = resolve; });
  } });
  try {
    await view.update({ invalidatedReason: '已被新草稿替代' });
    assert.equal(quoteSignal.aborted, true);
    await view.act(() => resolveQuote(quote('10')));
    assert.equal(view.button('准备交易'), undefined);
    assert.equal(view.find((node) => node.type === 'input').props.disabled, true);
    await view.update({ invalidatedReason: undefined, autoPreview: false });
    assert.equal(view.button('获取新报价').props.disabled, false);
  } finally { view.unmount(); }
});

test('verified failure resolves an unknown lock while verified success remains terminal', async () => {
  const pending = { status: 'pending', stage: 'reconcile', request_id: 'order-1', error_code: 'EXECUTION_STATUS_UNKNOWN' };
  const view = await card({}, { tradeStatus: pending });
  try {
    assert.equal(view.calls.length, 0);
    await view.update({ tradeStatus: { ...pending, status: 'failed', stage: 'confirm', error_code: 'CHAIN_TRANSACTION_FAILED' }, autoPreview: false });
    assert.equal(view.find((node) => node.type === 'input').props.disabled, false);
    await view.act(() => view.button('查看报价').props.onClick());
    assert.equal(view.calls.length, 1);
    await view.update({ tradeStatus: { ...pending, status: 'success', stage: 'confirm', error_code: null, signature: 'sig' } });
    assert.equal(view.find((node) => node.type === 'input').props.disabled, true);
    assert.match(view.text(), /链上已确认/);
  } finally { view.unmount(); }
});

test('a route rejected by wallet preflight never exposes an enabled prepare action', async () => {
  const view = await card({ previewSwapByTokens: async (amount) => ({ ...quote(amount), submission: { enabled: false, code: 'TRANSACTION_ROUTE_UNSUPPORTED', details: { route_reason: 'router' } } }) });
  try {
    assert.equal(view.button('当前路线不可交易').props.disabled, true);
  } finally { view.unmount(); }
});

test('a late pending query cannot replace a confirmed status received through props', async () => {
  const lifecycle = await import('../src/lib/chatTradeLifecycle.ts');
  let resolveQuery;
  const changes = [];
  const pending = { status: 'pending', stage: 'reconcile', request_id: 'order-1', error_code: 'EXECUTION_STATUS_UNKNOWN' };
  const view = await componentHarness(new URL('../src/components/ChatTradeStatusCard.tsx', import.meta.url), 'ChatTradeStatusCard', {
    '../api/chat': { postTradeStatus: async () => ({ ok: true }) },
    '../api/swap': {
      getJupiterIntent: () => new Promise((resolve) => { resolveQuery = resolve; }),
      reconcileJupiterIntent: async () => ({ ok: true, intent: { requestId: 'order-1', state: 'unknown' } }),
    },
    '../lib/swapRecovery': recovery,
    '../lib/chatTradeLifecycle': lifecycle,
    '../lib/swapStatusPolling': polling,
  }, { status: pending, onStatusChange: (status) => changes.push(status) }, { setTimeout, clearTimeout });
  try {
    await view.act(() => view.button('查询链上状态').props.onClick());
    await view.update({ status: { ...pending, status: 'success', signature: 'sig', stage: 'confirm', error_code: null } });
    await view.act(() => resolveQuery({ ok: true, intent: { requestId: 'order-1', state: 'unknown' } }));
    assert.match(view.text(), /链上已确认/);
    assert.equal(view.button('查询链上状态'), undefined);
    assert.deepEqual(changes, []);
  } finally { view.unmount(); }
});

for (const terminal of ['expired', 'confirmed']) {
  test(`status card automatically reaches ${terminal} without a manual click`, async t => {
    const tradeLifecycle = await import('../src/lib/chatTradeLifecycle.ts');
    t.mock.timers.enable({ apis: ['setTimeout'] });
    const posts = [], changes = [];
    let reads = 0, successRefreshes = 0;
    const pending = {
      status: 'pending', stage: 'reconcile', request_id: 'auto-order', signature: 'sig',
      error_code: 'EXECUTION_STATUS_UNKNOWN',
    };
    const view = await componentHarness(new URL('../src/components/ChatTradeStatusCard.tsx', import.meta.url), 'ChatTradeStatusCard', {
      '../api/chat': { postTradeStatus: async status => { posts.push(status); return { ok: true }; } },
      '../api/swap': {
        getJupiterIntent: async () => ({ ok: true, intent: { requestId: 'auto-order', state: 'unknown', signature: 'sig' } }),
        reconcileJupiterIntent: async () => {
          reads += 1;
          return { ok: true, intent: {
            requestId: 'auto-order', state: reads < 3 ? 'unknown' : terminal, signature: 'sig',
            errorCode: reads < 3 ? 'signature_not_found' : terminal === 'expired' ? 'transaction_expired' : null,
          } };
        },
      },
      '../lib/swapRecovery': recovery,
      '../lib/chatTradeLifecycle': tradeLifecycle,
      '../lib/swapStatusPolling': polling,
    }, {
      status: pending, sessionId: 'session', onStatusChange: status => changes.push(status),
      onRecoveredSuccess: () => { successRefreshes += 1; },
    }, { setTimeout, clearTimeout });
    try {
      assert.match(view.text(), /已开启自动查询/);
      await view.act(() => t.mock.timers.tick(3_000));
      await view.act(() => t.mock.timers.tick(3_000));
      assert.equal(reads, 2);
      assert.equal(posts.length, 0, 'unchanged pending checks must not append history');
      await view.act(() => t.mock.timers.tick(3_000));
      assert.equal(reads, 3);
      assert.match(view.text(), terminal === 'expired' ? /未成交 · 交易已过期/ : /链上已确认/);
      assert.equal(view.button('查询链上状态'), undefined);
      assert.equal(posts.length, 1);
      assert.equal(changes.length, 1);
      assert.equal(successRefreshes, terminal === 'confirmed' ? 1 : 0);
      await view.act(() => t.mock.timers.tick(60_000));
      assert.equal(reads, 3, 'terminal status stops polling');
    } finally { view.unmount(); }
  });
}

test('high price impact or low tech score renders danger alert and red CTA button', async () => {
  const highImpactView = await card({
    previewSwapByTokens: async (amount) => ({
      ...quote(amount),
      priceImpactPct: '4.2',
      risk: { score: 45, warnings: ['头部持仓集中度很高'] },
    }),
  });
  try {
    const dangerAlert = highImpactView.find(
      (node) => typeof node.props?.className === 'string' && node.props.className.includes('chat-swap-review-danger'),
    );
    assert.ok(dangerAlert, 'severe risk quote should render a danger alert box');
    assert.match(highImpactView.text(), /4\.2000%.*45\/100/);
    const prepareButton = highImpactView.button('准备交易');
    assert.ok(prepareButton);
    assert.match(String(prepareButton.props?.className || ''), /\bis-danger\b/);
  } finally {
    highImpactView.unmount();
  }
});
