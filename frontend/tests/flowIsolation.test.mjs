import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { componentHarness } from './helpers/componentHarness.mjs';

const noop = () => {};
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
};
const src = new URL('../src/', import.meta.url);
const libs = readdirSync(new URL('lib/', src)).filter(f => f.endsWith('.ts')).map(f => new URL(`lib/${f}`, src));
const localModules = [...libs, new URL('components/chat/messages.ts', src), new URL('components/portfolio/format.ts', src)];
const location = { pathname: '/chat', search: '', state: null };
class ApiError extends Error { constructor(status) { super('unavailable'); this.status = status; } }
class ApiRequestAbortedError extends Error { constructor(reason) { super(reason); this.reason = reason; } }
function setup() {
  let stored, clears = 0;
  const values = new Map();
  const localStorage = { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
  const browser = { localStorage, sessionStorage: localStorage, setTimeout: () => 1, clearTimeout: noop,
    setInterval: () => 1, clearInterval: noop, requestAnimationFrame: () => 1, cancelAnimationFrame: noop,
    addEventListener: noop, removeEventListener: noop,
    document: { visibilityState: 'visible', addEventListener: noop, removeEventListener: noop } };
  let ctx = { userId: 'addr_sol_walletA', authReady: true, newChatTick: 0, portfolioRefreshTick: 0,
    setActiveSessionId: noop, bumpHistoryRefresh: noop, bumpPortfolioRefresh: noop, onResumeConsumed: noop };
  const imports = {
    'react-router-dom': { useNavigate: () => noop, useLocation: () => location },
    '../context/TradingContext': {
      useTradingContext: () => ctx,
      useAuthContext: () => ctx,
      useRefreshSignals: () => ctx,
      useSessionNav: () => ctx,
      TradingContext: { Provider: 'provider' },
    },
    '../api/client': { ApiError, ApiRequestAbortedError, apiRequestAbortReason: e => e.reason },
    '../api/chat': {},
    '../lib/tradingUserId': { getStoredTradingSessionId: () => stored,
      setStoredTradingSessionId: id => { stored = id; }, clearStoredTradingSessionId: () => { stored = undefined; },
      clearLegacyAuthStorage: noop, clearWeb3Auth: () => clears++, setStoredTradingUserId: noop },
    '../api/prompts': { getRecommendedPrompts: async () => ({ ok: true, prompts: [] }) },
    '../api/sessions': { getChatSessionDetail: async () => ({ ok: true, messages: [{ role: 'user', content: 'B question' }, { role: 'assistant', content: 'B answer' }] }) },
  };
  return { imports, browser, ctx: () => ctx, change: patch => { ctx = { ...ctx, ...patch }; }, stored: () => stored, clears: () => clears };
}

for (const switchTo of ['new', 'history', 'wallet']) {
  test(`late chat result cannot enter ${switchTo} scope, which is immediately usable`, async () => {
    const s = setup(), pending = deferred(); let signal, onEvent;
    s.imports['../api/chat'] = { postTradingChatStream: (_text, _uid, _sid, event, abort) => { signal = abort; onEvent = event; return pending.promise; } };
    const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
    const completion = view.read().submitMessage('A question'); await view.flush();
    onEvent({ type: 'answer_delta', delta: 'buffered A' });
    s.change(switchTo === 'new' ? { newChatTick: 1 } : switchTo === 'history' ? { resumeSessionId: 'B' } : { userId: 'addr_sol_walletB' });
    await view.update({});
    assert.equal(signal.aborted, true); assert.equal(view.read().loading, false);
    pending.resolve({ ok: true, session_id: 'A', reply: 'late A' }); await completion; await view.flush();
    assert.equal(view.read().sessionId, switchTo === 'history' ? 'B' : undefined);
    assert.equal(s.stored(), switchTo === 'history' ? 'B' : undefined);
    assert.equal(view.read().messages.some(m => m.content.includes('late A')), false);
    assert.equal(view.read().streamingReply, '');
    view.unmount();
  });
}

test('late session-not-found failure cannot retry after navigation', async () => {
  const s = setup(), pending = deferred(); let calls = 0;
  s.imports['../api/chat'] = { postTradingChatStream: () => { calls++; return pending.promise; } };
  const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
  const completion = view.read().submitMessage('question'); await view.flush();
  s.change({ newChatTick: 1 }); await view.update({});
  pending.reject(new Error('会话不存在')); await completion; await view.flush();
  assert.equal(calls, 1); assert.equal(view.read().messages.length, 0);
  view.unmount();
});

for (const status of [503, 401]) {
  test(`chat HTTP ${status} uses authentication status instead of matching login wording`, async () => {
    const s = setup(), navigations = [];
    const error = new ApiError(status);
    error.message = status === 503 ? '登录服务暂时不可用，请稍后重试' : '登录已过期或无效';
    s.imports['react-router-dom'].useNavigate = () => (...args) => navigations.push(args);
    s.imports['../api/chat'] = { postTradingChatStream: async () => { throw error; } };
    const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
    try {
      await view.read().submitMessage('查看持仓'); await view.flush();
      assert.equal(navigations.length, status === 401 ? 1 : 0);
      assert.equal(view.read().loading, false);
      if (status === 503) assert.match(view.read().messages.at(-1).content, /登录服务暂时不可用/);
    } finally { view.unmount(); }
  });
}

test('an old history completion cannot consume the newer navigation target', async () => {
  const s = setup(), requests = [], consumed = [];
  s.change({ resumeSessionId: 'A', onResumeConsumed: () => consumed.push(s.ctx().resumeSessionId) });
  s.imports['../api/sessions'] = { getChatSessionDetail: (_uid, sid, signal) => {
    const request = deferred(); requests.push({ ...request, sid, signal }); return request.promise;
  } };
  const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
  try {
    s.change({ resumeSessionId: 'B' }); await view.update({});
    assert.equal(requests[0].signal.aborted, true);
    requests[0].resolve({ ok: true, messages: [{ role: 'assistant', content: 'old A' }] }); await view.flush();
    assert.equal(consumed.length, 0); assert.equal(view.read().historyLoading, true);
    requests[1].resolve({ ok: true, messages: [{ role: 'assistant', content: 'current B' }] }); await view.flush();
    assert.deepEqual(consumed, ['B']); assert.equal(view.read().messages.at(-1).content, 'current B');
    assert.equal(s.stored(), 'B');
  } finally { view.unmount(); }
});

test('history navigation waits for authentication and keeps the selected target', async () => {
  const s = setup(), consumed = [], calls = [];
  s.change({ authReady: false, resumeSessionId: 'A', onResumeConsumed: () => consumed.push('A') });
  s.imports['../api/sessions'] = { getChatSessionDetail: async (_uid, sid) => {
    calls.push(sid); return { ok: true, messages: [{ role: 'assistant', content: 'history A' }] };
  } };
  const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
  try {
    assert.equal(calls.length, 0); assert.equal(consumed.length, 0);
    s.change({ authReady: true }); await view.update({});
    assert.deepEqual(calls, ['A']); assert.deepEqual(consumed, ['A']);
    assert.equal(view.read().messages.at(-1).content, 'history A');
  } finally { view.unmount(); }
});

test('fresh portfolio wins over an old cache response; wallet switches clear old assets and activities', async () => {
  const s = setup(), requests = [], activities = [];
  s.imports['../api/portfolio'] = {
    getWalletPortfolio: (uid, options) => { const r = deferred(); requests.push({ ...r, uid, options }); return r.promise; },
    getWalletActivities: () => { const r = deferred(); activities.push(r); return r.promise; },
  };
  const view = await componentHarness(new URL('hooks/usePortfolioController.ts', src), 'usePortfolioController', s.imports, {}, s.browser, localModules);
  const fresh = view.read().load(true); await view.flush();
  assert.equal(requests[0].options.signal.aborted, true);
  assert.equal(requests[1].options.timeoutMs, 30000);
  requests[1].resolve({ ok: true, user_id: s.ctx().userId, summary: 'new balance' }); await fresh; await view.flush();
  requests[0].resolve({ ok: true, user_id: s.ctx().userId, summary: 'old balance' }); await view.flush();
  assert.equal(view.read().summary, 'new balance'); assert.equal(requests.length, 2);
  s.change({ userId: 'addr_sol_walletB' }); await view.update({});
  activities[0].resolve({ ok: true, activities: [{ signature: 'A trade' }] }); await view.flush();
  assert.equal(view.read().summary, ''); assert.equal(view.read().activities.length, 0);
  view.unmount();
});

test('confirmed trade triggers one fresh request in an existing chat portfolio card', async () => {
  const s = setup(), calls = [];
  s.imports['../api/portfolio'] = { getWalletPortfolio: async (_uid, options) => { calls.push(options); return { ok: true, user_id: s.ctx().userId, by_chain_tokens: { solana: [] } }; } };
  s.imports['./TokenAvatar'] = { TokenAvatar: () => null }; s.imports['./ChatPortfolioCard.module.css'] = { default: { sellButton: 'sellButton' } };
  const view = await componentHarness(new URL('components/ChatPortfolioCard.tsx', src), 'ChatPortfolioCard', s.imports,
    { value: { owner_id: s.ctx().userId, chain: 'solana' }, isHistory: true, onDetails: noop }, s.browser, localModules);
  assert.equal(calls.length, 1); assert.equal(calls[0].refresh, false);
  s.change({ portfolioRefreshTick: 1 }); await view.update({});
  assert.equal(calls.length, 2); assert.equal(calls[1].refresh, true);
  view.unmount();
});

for (const status of [503, 401]) {
  test(`auth bootstrap ${status} distinguishes outage from logout and supports retry`, async () => {
    const s = setup(); let available = false;
    s.imports['../hooks/useWalletLinkSync'] = { useWalletLinkSync: () => ({ syncNow: noop }) };
    s.imports['../api/wallet'] = { getWalletAuthSession: async () => {
      if (!available) throw new ApiError(status);
      return { ok: true, user_id: s.ctx().userId, expires_at: new Date(Date.now() + 86400000).toISOString() };
    }, postWalletAuthLogout: async () => ({ ok: true }) };
    // The provider imports its context from the same directory.
    s.imports['./TradingContext'] = s.imports['../context/TradingContext'];
    const view = await componentHarness(new URL('context/TradingProvider.tsx', src), 'TradingProvider', s.imports, { children: null }, s.browser, localModules);
    let value = view.read().props.value;
    assert.equal(value.authReady, status === 401); assert.equal(s.clears(), status === 401 ? 1 : 0);
    assert.equal(Boolean(value.authError), status === 503); assert.equal(value.isLoggedIn, false);
    available = true; await value.retryAuth(); await view.flush(); value = view.read().props.value;
    assert.equal(value.authReady, true); assert.equal(value.isLoggedIn, true); assert.equal(value.authError, undefined);
    view.unmount();
  });
}

test('a late bootstrap failure cannot invalidate a freshly signed-in account', async () => {
  const s = setup(), pending = deferred(); let calls = 0;
  s.imports['../hooks/useWalletLinkSync'] = { useWalletLinkSync: () => ({ syncNow: noop }) };
  s.imports['../api/wallet'] = { getWalletAuthSession: () => ++calls === 1 ? pending.promise
    : Promise.resolve({ ok: true, user_id: 'addr_sol_new', expires_at: new Date(Date.now() + 86400000).toISOString() }),
  postWalletAuthLogout: async () => ({ ok: true }) };
  s.imports['./TradingContext'] = s.imports['../context/TradingContext'];
  const view = await componentHarness(new URL('context/TradingProvider.tsx', src), 'TradingProvider', s.imports, { children: null }, s.browser, localModules);
  view.read().props.value.onWeb3Login('addr_sol_new'); await view.flush();
  pending.reject(new ApiError(401)); await view.flush();
  const value = view.read().props.value;
  assert.equal(value.userId, 'addr_sol_new'); assert.equal(value.isLoggedIn, true);
  assert.equal(s.clears(), 0); assert.equal(value.authError, undefined);
  view.unmount();
});

test('confirmed follow-up uses request ID, deduplicates callbacks, and ignores a late result after navigation', async () => {
  const s = setup(), calls = [], requests = [];
  s.imports['../api/chat'] = { postSwapSuggestions: params => {
    calls.push(params); const r = deferred(); requests.push(r); return r.promise;
  } };
  const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
  await view.read().loadSessionHistory('B'); await view.flush();
  const first = view.read().loadPostSwapFollowUp({ requestId: 'verified-1' });
  const second = view.read().loadPostSwapFollowUp({ requestId: 'verified-1' });
  assert.equal(calls[0].requestId, 'verified-1'); assert.equal(calls[0].sessionId, 'B');
  assert.equal(Object.hasOwn(calls[0], 'outputAmount'), false);
  requests[0].resolve({ ok: true, assistant_message_id: 42, reply: 'confirmed receipt' });
  requests[1].resolve({ ok: true, assistant_message_id: 42, reply: 'confirmed receipt' });
  await Promise.all([first, second]); await view.flush();
  assert.equal(view.read().messages.filter(m => m.id === 42).length, 1);
  const late = view.read().loadPostSwapFollowUp({ requestId: 'verified-2' });
  s.change({ newChatTick: 1 }); await view.update({});
  requests[2].resolve({ ok: true, assistant_message_id: 43, reply: 'late receipt' });
  await late; await view.flush(); assert.equal(view.read().messages.length, 0);
  view.unmount();
});

test('TradingProvider does not re-verify auth session when route navigation changes navigate reference', async () => {
  const s = setup();
  let authCalls = 0;
  let currentPath = '/history';
  s.imports['react-router-dom'] = {
    useNavigate: () => (to) => { currentPath = String(to); },
    useLocation: () => ({ pathname: currentPath, search: '', state: null }),
  };
  s.imports['../hooks/useWalletLinkSync'] = { useWalletLinkSync: () => ({ syncNow: noop }) };
  s.imports['../api/wallet'] = {
    getWalletAuthSession: async () => {
      authCalls += 1;
      return { ok: true, user_id: 'addr_sol_walletA', expires_at: new Date(Date.now() + 86400000).toISOString() };
    },
    postWalletAuthLogout: async () => ({ ok: true }),
  };
  s.imports['./TradingContext'] = s.imports['../context/TradingContext'];
  const view = await componentHarness(new URL('context/TradingProvider.tsx', src), 'TradingProvider', s.imports, { children: null }, s.browser, localModules);
  try {
    assert.equal(authCalls, 1);
    assert.equal(view.read().props.value.authReady, true);
    assert.equal(view.read().props.value.isLoggedIn, true);
    view.read().props.value.continueChatSession('sess-1');
    await view.update({ children: null });
    assert.equal(currentPath, '/chat');
    assert.equal(authCalls, 1);
    assert.equal(view.read().props.value.authReady, true);
    assert.equal(view.read().props.value.isLoggedIn, true);
  } finally {
    view.unmount();
  }
});

test('history load 500 error displays friendly Chinese copy without leaking ApiError class name', async () => {
  const s = setup();
  s.imports['../api/sessions'] = {
    getChatSessionDetail: async () => {
      const error = new ApiError(500);
      error.message = 'Internal Server Error';
      throw error;
    },
  };
  const view = await componentHarness(new URL('hooks/useChatController.ts', src), 'useChatController', s.imports, {}, s.browser, localModules);
  try {
    await view.read().loadSessionHistory('sess-500');
    await view.flush();
    const message = view.read().historyLoadError || '';
    assert.match(message, /历史会话加载失败：服务暂时不可用/);
    assert.doesNotMatch(message, /ApiError|Internal Server Error/);
  } finally {
    view.unmount();
  }
});
