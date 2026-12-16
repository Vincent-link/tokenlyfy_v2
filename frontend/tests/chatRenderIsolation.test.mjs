import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { componentHarness } from './helpers/componentHarness.mjs';

const src = new URL('../src/', import.meta.url);
const libs = readdirSync(new URL('lib/', src))
  .filter((f) => f.endsWith('.ts'))
  .map((f) => new URL(`lib/${f}`, src));

const noop = () => {};

function createBrowser() {
  const store = new Map();
  const storage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
    removeItem: (k) => store.delete(k),
  };
  return {
    localStorage: storage,
    sessionStorage: storage,
    setTimeout: () => 1,
    clearTimeout: noop,
    setInterval: () => 1,
    clearInterval: noop,
    addEventListener: noop,
    removeEventListener: noop,
    document: { visibilityState: 'visible', addEventListener: noop, removeEventListener: noop },
    crypto: globalThis.crypto,
  };
}

test('ChatComposer isolates typing state locally without triggering parent re-renders', async () => {
  const composerInputRef = { current: '' };
  const submitted = [];
  let parentStateMutations = 0;

  const controller = {
    abortControllerRef: { current: null },
    authReady: true,
    composerDraft: { text: '', version: 0 },
    composerInputRef,
    draftAssets: [],
    historyLoading: false,
    loading: false,
    setDraftAssets: () => {
      parentStateMutations += 1;
    },
    submitMessage: (text, assets) => {
      submitted.push({ text, assets });
    },
  };

  const view = await componentHarness(
    new URL('components/chat/ChatComposer.tsx', src),
    'ChatComposer',
    {
      '../../api/client': { ApiRequestAbortedError: class ApiRequestAbortedError extends Error {} },
      '../AssetIdentity': { AssetIdentity: () => null },
    },
    { controller },
    createBrowser(),
    libs,
  );

  try {
    assert.equal(
      view.find((n) => n.type === 'button')?.props.disabled,
      true,
      'send button must be disabled when input is empty',
    );
    await view.act(() =>
      view.find((n) => n.type === 'input').props.onChange({ target: { value: '   ' } }),
    );
    assert.equal(
      view.find((n) => n.type === 'button')?.props.disabled,
      true,
      'send button must remain disabled for whitespace-only input',
    );
    const typed = '帮我检查 SOL 和 USDC 的最新报价与滑点风险';
    for (let i = 1; i <= typed.length; i += 1) {
      const input = view.find((n) => n.type === 'input');
      assert.ok(input, 'expected composer input element');
      await view.act(() => input.props.onChange({ target: { value: typed.slice(0, i) } }));
    }
    assert.equal(
      view.find((n) => n.type === 'button')?.props.disabled,
      false,
      'send button must be enabled when non-empty text is present',
    );

    assert.equal(composerInputRef.current, typed);
    assert.equal(parentStateMutations, 0, 'typing must not mutate parent controller state');
    assert.equal(view.find((n) => n.type === 'input').props.value, typed);

    // IME composition Enter (CJK) must NOT submit prematurely
    await view.act(() =>
      view.find((n) => n.type === 'input').props.onKeyDown({
        key: 'Enter',
        nativeEvent: { isComposing: true },
      }),
    );
    await view.act(() =>
      view.find((n) => n.type === 'input').props.onKeyDown({
        key: 'Enter',
        keyCode: 229,
      }),
    );
    assert.deepEqual(submitted, [], 'Enter during IME composition must not submit');

    // Pressing Enter submits the exact local input text
    await view.act(() => view.find((n) => n.type === 'input').props.onKeyDown({ key: 'Enter' }));
    assert.deepEqual(submitted, [{ text: typed, assets: [] }]);

    // External programmatic reset via composerDraft version bump syncs input cleanly
    await view.update({
      controller: { ...controller, composerDraft: { text: '', version: 1 } },
    });
    assert.equal(view.find((n) => n.type === 'input').props.value, '');
    assert.equal(composerInputRef.current, '');
  } finally {
    view.unmount();
  }
});

test('TradingProvider keeps AuthContext referentially stable when refresh or session signals change', async () => {
  const providerTags = {
    auth: 'AuthProvider',
    refresh: 'RefreshProvider',
    session: 'SessionProvider',
    trading: 'TradingProvider',
  };
  const browser = createBrowser();
  const stableLocation = { pathname: '/chat', search: '', state: null };
  const stableSyncNow = async () => {};
  const imports = {
    'react-router-dom': {
      useNavigate: () => noop,
      useLocation: () => stableLocation,
    },
    './TradingContext': {
      TradingContext: { Provider: providerTags.trading },
      AuthContext: { Provider: providerTags.auth },
      RefreshSignalsContext: { Provider: providerTags.refresh },
      SessionNavContext: { Provider: providerTags.session },
    },
    '../hooks/useWalletLinkSync': { useWalletLinkSync: () => ({ syncNow: stableSyncNow }) },
    '../api/client': { ApiError: class ApiError extends Error { constructor(s) { super(); this.status = s; } } },
    '../api/wallet': {
      getWalletAuthSession: async () => ({
        ok: true,
        user_id: 'addr_sol_walletA',
        expires_at: new Date(Date.now() + 86_400_000).toISOString(),
      }),
      postWalletAuthLogout: async () => ({ ok: true }),
    },
  };

  const view = await componentHarness(
    new URL('context/TradingProvider.tsx', src),
    'TradingProvider',
    imports,
    { children: null },
    browser,
    libs,
  );

  try {
    const readProviders = () => ({
      auth: view.find((n) => n.type === providerTags.auth).props.value,
      refresh: view.find((n) => n.type === providerTags.refresh).props.value,
      session: view.find((n) => n.type === providerTags.session).props.value,
    });

    const v1 = readProviders();
    assert.equal(v1.auth.userId, 'addr_sol_walletA');
    assert.equal(v1.refresh.portfolioRefreshTick, 0);
    assert.equal(v1.session.activeSessionId, undefined);

    // Mutate refresh tick and active session
    await view.act(() => {
      v1.refresh.bumpPortfolioRefresh();
      v1.session.setActiveSessionId('session-42');
    });

    const v2 = readProviders();
    assert.equal(
      Object.is(v2.auth, v1.auth),
      true,
      'AuthContext value must remain referentially identical across refresh/session updates',
    );
    assert.equal(v2.refresh.portfolioRefreshTick, 1);
    assert.equal(v2.session.activeSessionId, 'session-42');

    // Mutate only session selection — both AuthContext and RefreshSignalsContext stay stable
    await view.act(() => {
      v2.session.setActiveSessionId('session-99');
    });

    const v3 = readProviders();
    assert.equal(Object.is(v3.auth, v1.auth), true);
    assert.equal(
      Object.is(v3.refresh, v2.refresh),
      true,
      'RefreshSignalsContext value must remain stable when only activeSessionId changes',
    );
    assert.equal(v3.session.activeSessionId, 'session-99');
  } finally {
    view.unmount();
  }
});
