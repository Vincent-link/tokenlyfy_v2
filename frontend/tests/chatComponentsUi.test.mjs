import assert from 'node:assert/strict';
import test from 'node:test';
import { componentHarness } from './helpers/componentHarness.mjs';

const componentUrl = new URL('../src/components/chat/AssistantMessageContent.tsx', import.meta.url);
const progressComponentUrl = new URL('../src/components/chat/ChatProgress.tsx', import.meta.url);
const localModules = [
  '../src/lib/executionTrace.ts',
  '../src/lib/inlineNextSteps.ts',
  '../src/lib/chatAssets.ts',
  '../src/lib/engineEvents.ts',
  '../src/components/chat/AssistantMessageContent.tsx',
].map((path) => new URL(path, import.meta.url));

function createBrowser() {
  return {
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    document: {},
    crypto: globalThis.crypto,
  };
}

function createImports() {
  const MarkdownStub = ({ children }) => ({ type: 'markdown', props: { children } });
  return {
    './SafeMarkdown': { SafeMarkdown: MarkdownStub },
    'react-markdown': {
      __esModule: true,
      default: MarkdownStub,
    },
    'remark-gfm': {
      __esModule: true,
      default: () => {},
    },
  };
}

function nodeText(node) {
  if (node == null || typeof node === 'boolean') return '';
  if (Array.isArray(node)) return node.map(nodeText).join('');
  return typeof node === 'object' ? nodeText(node.props?.children) : String(node);
}

function hasClass(node, className) {
  return typeof node?.props?.className === 'string' &&
    node.props.className.split(/\s+/).includes(className);
}

test('ChatExecutionTrace returns null on empty, nullish, or whitespace input', async () => {
  for (const text of [undefined, null, '', '   \n\t  ']) {
    const view = await componentHarness(
      componentUrl,
      'ChatExecutionTrace',
      createImports(),
      { text },
      createBrowser(),
      localModules,
    );
    try {
      assert.equal(view.read(), null);
    } finally {
      view.unmount();
    }
  }
});

test('ChatExecutionTrace renders collapsed <details> with thinking preview, optional duration, and structured timeline steps', async () => {
  const traceText = [
    '校验钱包 · Ezvp...9aZ5 已就绪',
    '钱包余额工具 · 查询完成（0.4 秒）',
    '仅标题步骤',
  ].join('\n');

  const view = await componentHarness(
    componentUrl,
    'ChatExecutionTrace',
    createImports(),
    { text: traceText, durationMs: 2400 },
    createBrowser(),
    localModules,
  );
  try {
    const details = view.find((node) => node.type === 'details');
    assert.ok(details, 'expected <details> root');
    assert.ok(!details.props.open, 'expected <details> to be collapsed by default');
    assert.ok(hasClass(details, 'chat-execution-trace'));

    const summary = view.find((node) => node.type === 'summary');
    assert.ok(summary, 'expected <summary>');
    const summaryText = nodeText(summary);
    assert.ok(summaryText.includes('已思考 2.4 秒'));
    assert.ok(summaryText.includes('3 步'));
    assert.ok(summaryText.includes('校验钱包 → 钱包余额工具 → 仅标题步骤'));

    const list = view.find((node) => node.type === 'ol' && hasClass(node, 'chat-execution-trace-list'));
    assert.ok(list, 'expected <ol class="chat-execution-trace-list">');

    const items = view.nodes().filter((node) => node.type === 'li' && hasClass(node, 'chat-execution-trace-step'));
    assert.equal(items.length, 3);

    const titles = view.nodes()
      .filter((node) => hasClass(node, 'chat-execution-trace-step-title'))
      .map(nodeText);
    const detailsText = view.nodes()
      .filter((node) => hasClass(node, 'chat-execution-trace-step-detail'))
      .map(nodeText);
    const durations = view.nodes()
      .filter((node) => hasClass(node, 'chat-execution-trace-step-duration'))
      .map(nodeText);
    assert.deepEqual(titles, ['校验钱包', '钱包余额工具', '仅标题步骤']);
    assert.deepEqual(detailsText, ['Ezvp...9aZ5 已就绪', '查询完成']);
    assert.deepEqual(durations, ['0.4s']);

    await view.update({ text: traceText, durationMs: undefined });
    const historySummaryText = nodeText(view.find((node) => node.type === 'summary'));
    assert.ok(historySummaryText.includes('思考过程'));
  } finally {
    view.unmount();
  }
});

test('ChatProgress expands live thinking timeline while thinking and auto-collapses when answer starts streaming', async () => {
  const baseController = {
    loading: true,
    progressSteps: ['Flash 语义解析 · 已识别意图', '钱包余额工具 · 正在查询'],
    engineEvents: [],
    streamingReply: '',
    thinkingStartedAt: Date.now() - 1200,
    thinkingDurationMs: undefined,
  };

  const view = await componentHarness(
    progressComponentUrl,
    'ChatProgress',
    createImports(),
    { controller: baseController },
    createBrowser(),
    localModules,
  );
  try {
    const avatar = view.find((node) => hasClass(node, 'message-avatar'));
    assert.ok(hasClass(avatar, 'is-thinking'), 'avatar should indicate active thinking');

    const toggle = view.find((node) => node.type === 'button' && hasClass(node, 'chat-thinking-toggle'));
    assert.ok(toggle);
    assert.equal(toggle.props['aria-expanded'], true, 'live thinking should be expanded by default');
    assert.ok(nodeText(toggle).includes('正在思考'));
    assert.ok(view.find((node) => hasClass(node, 'chat-execution-trace-list')), 'timeline should be visible while thinking');

    await view.update({
      controller: {
        ...baseController,
        progressSteps: ['Flash 语义解析 · 已识别意图', '钱包余额工具 · 查询完成（0.4 秒）'],
        streamingReply: '正在整理你的网络费明细：',
        thinkingDurationMs: 1800,
      },
    });

    const collapsedToggle = view.find((node) => node.type === 'button' && hasClass(node, 'chat-thinking-toggle'));
    assert.equal(collapsedToggle.props['aria-expanded'], false, 'should auto-collapse once streaming answer starts');
    assert.ok(nodeText(collapsedToggle).includes('已思考 1.8 秒'));
    assert.equal(view.find((node) => hasClass(node, 'chat-execution-trace-list')), undefined);

    await view.act(() => collapsedToggle.props.onClick());
    const manuallyExpandedToggle = view.find((node) => node.type === 'button' && hasClass(node, 'chat-thinking-toggle'));
    assert.equal(manuallyExpandedToggle.props['aria-expanded'], true, 'user should be able to manually re-expand during streaming');
    assert.ok(view.find((node) => hasClass(node, 'chat-execution-trace-list')));
  } finally {
    view.unmount();
  }
});

test('AssistantMessageContent adds .has-many for >=2 actions, omits it for 1 action, omits index badge, preserves click & markdown', async () => {
  const clicked = [];
  const oneAction = [
    { id: 'act-1', label: '检查 SOL 余量', kind: 'message', message: '我的 SOL 够付网络费吗？' },
  ];
  const twoActions = [
    ...oneAction,
    { id: 'act-2', label: '查看投资组合', kind: 'navigate', target: 'portfolio', description: '核对全部持仓' },
  ];

  const view = await componentHarness(
    componentUrl,
    'AssistantMessageContent',
    createImports(),
    {
      content: '第一段总结。\n\n第二段说明。',
      fallbackActions: oneAction,
      disabled: false,
      onAction: (action) => clicked.push(action),
    },
    createBrowser(),
    localModules,
  );
  try {
    const markdownNodes = view.nodes().filter((node) => node.type === 'markdown');
    assert.equal(markdownNodes.length, 1);
    assert.equal(markdownNodes[0].props.children, '第一段总结。\n\n第二段说明。');

    let list = view.find((node) => hasClass(node, 'chat-inline-actions-list'));
    assert.ok(list);
    assert.equal(hasClass(list, 'has-many'), false, 'single action must not add .has-many');
    assert.equal(
      view.nodes().some((node) => hasClass(node, 'chat-inline-action-index')),
      false,
      'must omit .chat-inline-action-index',
    );

    await view.update({ fallbackActions: twoActions });
    list = view.find((node) => hasClass(node, 'chat-inline-actions-list'));
    assert.ok(hasClass(list, 'has-many'), '>= 2 actions must add .has-many');

    const buttons = view.nodes().filter((node) => node.type === 'button' && hasClass(node, 'chat-inline-action'));
    assert.equal(buttons.length, 2);
    assert.equal(
      view.nodes().some((node) => hasClass(node, 'chat-inline-action-index')),
      false,
      'must omit .chat-inline-action-index for multi-action lists too',
    );

    await view.act(() => buttons[1].props.onClick());
    assert.equal(clicked.length, 1);
    assert.equal(clicked[0].id, 'act-2');
    assert.equal(clicked[0].kind, 'navigate');
    assert.equal(clicked[0].target, 'portfolio');

    await view.update({ fallbackActions: [] });
    assert.equal(view.find((node) => hasClass(node, 'chat-inline-actions')), undefined);
    const mdNoActions = view.nodes().filter((node) => node.type === 'markdown');
    assert.equal(mdNoActions.length, 1);
    assert.equal(mdNoActions[0].props.children, '第一段总结。\n\n第二段说明。');
  } finally {
    view.unmount();
  }
});

test('DepositModal exposes aria-labelledby and closes on Escape key', async () => {
  const listeners = new Map();
  const browser = {
    ...createBrowser(),
    addEventListener: (event, fn) => listeners.set(event, fn),
    removeEventListener: (event, fn) => {
      if (listeners.get(event) === fn) listeners.delete(event);
    },
  };
  let closed = 0;
  const view = await componentHarness(
    new URL('../src/components/DepositModal.tsx', import.meta.url),
    'DepositModal',
    {
      './DepositQrCode': {
        DepositQrCode: ({ address }) => ({ type: 'svg', props: { 'data-address': address } }),
      },
    },
    {
      open: true,
      address: 'BVfrinx3kgmjse2duShfVQq1nTNcyfQwTrWhAQGTAdJL',
      chainLabel: 'Solana',
      onClose: () => { closed += 1; },
    },
    browser,
    [],
  );
  try {
    const dialog = view.find((node) => node.props?.role === 'dialog');
    const heading = view.find((node) => node.type === 'h2');
    assert.ok(dialog, 'expected dialog node');
    assert.ok(heading, 'expected h2 heading');
    assert.ok(dialog.props['aria-labelledby'], 'expected aria-labelledby on dialog');
    assert.equal(dialog.props['aria-labelledby'], heading.props.id);

    const onKeyDown = listeners.get('keydown');
    assert.equal(typeof onKeyDown, 'function');
    let prevented = false;
    onKeyDown({ key: 'Escape', preventDefault: () => { prevented = true; } });
    assert.equal(prevented, true);
    assert.equal(closed, 1);
  } finally {
    view.unmount();
    assert.equal(listeners.has('keydown'), false);
  }
});

test('ChatPortfolioCard empty state exposes quick deposit, signed-address copy, and ZH/EN i18n without leaking on non-empty holdings', async () => {
  const walletAddress = '9UWXtestSolanaWalletAddress111111111111111s6Jj';
  const userId = `addr_sol_${walletAddress}`;
  const copiedValues = [];
  const clearedTimers = [];
  let nextTimerId = 10;
  let clipboardError = null;
  let currentLocale = 'zh';
  let portfolioResponse = {
    ok: true,
    user_id: userId,
    sync_status: 'fresh',
    connections: [{ chain_id: 'solana', address: 'UntrustedOtherAddress11111111111111111111111' }],
    by_chain_tokens: { solana: [{ kind: 'native', symbol: 'SOL', amount_human: '0' }] },
  };
  let depositClicks = 0;

  const browser = {
    ...createBrowser(),
    setTimeout: (_fn, _delay) => ++nextTimerId,
    clearTimeout: (id) => clearedTimers.push(id),
    navigator: {
      clipboard: {
        writeText: async (value) => {
          if (clipboardError) throw clipboardError;
          copiedValues.push(value);
        },
      },
    },
  };

  const portfolioLocalModules = [
    '../src/lib/chatAssets.ts',
    '../src/lib/chatPortfolio.ts',
    '../src/lib/portfolioSwapEntry.ts',
    '../src/lib/nativeStakeFeature.ts',
    '../src/components/portfolio/format.ts',
  ].map((path) => new URL(path, import.meta.url));

  const portfolioImports = {
    '../api/client': {
      ApiRequestAbortedError: class ApiRequestAbortedError extends Error {},
    },
    '../api/portfolio': {
      getWalletPortfolio: async () => portfolioResponse,
    },
    '../context/TradingContext': {
      useAuthContext: () => ({ userId, authReady: true }),
      useRefreshSignals: () => ({ portfolioRefreshTick: 0 }),
    },
    '../i18n/I18nContext': {
      useI18n: () => ({
        locale: currentLocale,
        isEn: currentLocale === 'en',
        setLocale: () => {},
        toggleLocale: () => {},
        pick: (zh, en) => (currentLocale === 'en' ? en : zh),
      }),
    },
    './TokenAvatar': { TokenAvatar: () => null },
    './ChatPortfolioCard.module.css': { default: { sellButton: 'sellButton' } },
  };

  const view = await componentHarness(
    new URL('../src/components/ChatPortfolioCard.tsx', import.meta.url),
    'ChatPortfolioCard',
    portfolioImports,
    {
      value: { owner_id: userId, chain: 'solana' },
      isHistory: false,
      onDetails: () => {},
      onDeposit: () => { depositClicks += 1; },
    },
    browser,
    portfolioLocalModules,
  );
  try {
    assert.ok(view.text().includes('未查询到可用代币持仓。'));
    const depositBtn = view.find((node) => node.type === 'button' && hasClass(node, 'chat-portfolio-deposit-btn'));
    const copyBtn = view.find((node) => node.type === 'button' && hasClass(node, 'chat-portfolio-copy-btn'));
    assert.ok(depositBtn, 'expected quick deposit button in empty state');
    assert.ok(copyBtn, 'expected copy address button in empty state');
    assert.equal(nodeText(depositBtn), '充值 SOL / USDC');
    assert.equal(nodeText(copyBtn), '复制充值地址');
    assert.ok(view.text().includes('仅支持通过 Solana（SOL / SPL）网络向当前绑定地址充值。'));

    await view.act(() => depositBtn.props.onClick());
    assert.equal(depositClicks, 1);

    await view.act(() => copyBtn.props.onClick());
    assert.deepEqual(copiedValues, [walletAddress]);
    const copiedBtn = view.find((node) => node.type === 'button' && hasClass(node, 'chat-portfolio-copy-btn'));
    assert.equal(nodeText(copiedBtn), '已复制地址 ✓');

    clipboardError = new Error('clipboard denied');
    await view.act(() => copiedBtn.props.onClick());
    assert.equal(copiedValues.length, 1);
    assert.equal(
      nodeText(view.find((node) => node.type === 'button' && hasClass(node, 'chat-portfolio-copy-btn'))),
      '复制失败，请手动复制',
    );

    currentLocale = 'en';
    portfolioResponse = {
      ok: true,
      user_id: userId,
      sync_status: 'cached',
      synced_at: '2026-12-16T10:00:00Z',
      connections: [{ chain_id: 'solana', address: walletAddress }],
      by_chain_tokens: { solana: [{ kind: 'native', symbol: 'SOL', amount_human: '0' }] },
    };
    await view.update({
      value: { owner_id: userId, chain: 'solana' },
      isHistory: true,
      onDetails: () => {},
      onDeposit: () => { depositClicks += 1; },
    });
    assert.ok(view.text().includes('No available token balances found.'));
    assert.equal(nodeText(view.find((node) => hasClass(node, 'chat-portfolio-deposit-btn'))), 'Deposit SOL / USDC');
    assert.equal(nodeText(view.find((node) => hasClass(node, 'chat-portfolio-copy-btn'))), 'Copy Deposit Address');
    assert.ok(view.text().includes('Deposit via the Solana (SOL / SPL) network only to your bound address.'));

    await view.act(() => view.find((node) => hasClass(node, 'chat-portfolio-copy-btn')).props.onClick());
    assert.equal(
      nodeText(view.find((node) => hasClass(node, 'chat-portfolio-copy-btn'))),
      'Copy failed — copy manually',
    );

    portfolioResponse = {
      ok: true,
      user_id: userId,
      sync_status: 'cached',
      connections: [{ chain_id: 'solana', address: walletAddress }],
      by_chain_tokens: { solana: [] },
    };
    await view.act(() => view.find((node) => node.props?.['aria-label'] === 'Refresh holdings').props.onClick());
    assert.ok(view.text().includes('No snapshot cached yet — click Refresh to sync.'));

    portfolioResponse = {
      ok: true,
      user_id: userId,
      sync_status: 'fresh',
      connections: [{ chain_id: 'solana', address: walletAddress }],
      by_chain_tokens: { solana: [{ kind: 'native', symbol: 'SOL', amount_human: '0.5', usd_estimate: '75' }] },
    };
    await view.update({ isHistory: false });
    assert.equal(view.find((node) => hasClass(node, 'chat-portfolio-empty')), undefined);
    assert.equal(view.find((node) => hasClass(node, 'chat-portfolio-deposit-btn')), undefined);
    assert.equal(view.find((node) => hasClass(node, 'chat-portfolio-copy-btn')), undefined);
  } finally {
    view.unmount();
    assert.ok(clearedTimers.length >= 1, 'expected copy feedback timer cleanup on unmount or reset');
  }
});

test('ChatPortfolioCard refuses untrusted connection address when userId is not addr_sol_ and ChatMessageList gates onDeposit', async () => {
  const legacyUserId = 'legacy-user-1';
  const legacyPortfolioImports = {
    '../api/client': { ApiRequestAbortedError: class ApiRequestAbortedError extends Error {} },
    '../api/portfolio': {
      getWalletPortfolio: async () => ({
        ok: true,
        user_id: legacyUserId,
        sync_status: 'fresh',
        connections: [{ chain_id: 'solana', address: 'UntrustedOtherAddress11111111111111111111111' }],
        by_chain_tokens: { solana: [] },
      }),
    },
    '../context/TradingContext': {
      useAuthContext: () => ({ userId: legacyUserId, authReady: true }),
      useRefreshSignals: () => ({ portfolioRefreshTick: 0 }),
    },
    './TokenAvatar': { TokenAvatar: () => null },
    './ChatPortfolioCard.module.css': { default: { sellButton: 'sellButton' } },
  };
  const legacyView = await componentHarness(
    new URL('../src/components/ChatPortfolioCard.tsx', import.meta.url),
    'ChatPortfolioCard',
    legacyPortfolioImports,
    {
      value: { owner_id: legacyUserId, chain: 'solana' },
      isHistory: false,
      onDetails: () => {},
      onDeposit: () => {},
    },
    createBrowser(),
    [
      '../src/lib/chatAssets.ts',
      '../src/lib/chatPortfolio.ts',
      '../src/lib/portfolioSwapEntry.ts',
      '../src/lib/nativeStakeFeature.ts',
      '../src/components/portfolio/format.ts',
    ].map((path) => new URL(path, import.meta.url)),
  );
  try {
    assert.ok(legacyView.text().includes('未查询到可用代币持仓。'));
    assert.equal(legacyView.find((node) => hasClass(node, 'chat-portfolio-deposit-btn')), undefined);
    assert.equal(legacyView.find((node) => hasClass(node, 'chat-portfolio-copy-btn')), undefined);
  } finally {
    legacyView.unmount();
  }

  let depositOpened = 0;
  const PortfolioCardStub = ({ onDeposit }) => ({ type: 'portfolio-stub', props: { onDeposit } });
  const listImports = {
    '../../lib/chatHistoryPolicy': {
      getReplyRetryMessage: () => undefined,
      isRecoverableReply: () => false,
      isSupportedSwapIntent: () => false,
    },
    '../../lib/chatTradeLifecycle': { tradeCardInvalidationReason: () => undefined },
    '../../lib/swapRecovery': { isUnresolvedSwapStatus: () => false },
    '../AssetIdentity': { AssetIdentity: () => null },
    '../ChatDepositCard': { ChatDepositCard: () => null },
    '../ChatMemoryCard': { ChatMemoryCard: () => null },
    '../ChatPortfolioCard': { ChatPortfolioCard: PortfolioCardStub },
    '../ChatPriceAlertCard': { ChatPriceAlertCard: () => null },
    '../ChatSwapReviewCard': { ChatSwapReviewCard: () => null },
    '../ChatTradeStatusCard': { ChatTradeStatusCard: () => null },
    './AssistantMessageContent': {
      AssistantMessageContent: ({ children }) => ({ type: 'assistant-stub', props: { children } }),
      ChatExecutionTrace: () => null,
    },
    './messages': { messageRenderKey: (m, i) => `msg-${m.id ?? i}` },
  };
  const makeController = (depositAddress) => ({
    bumpHistoryRefresh: () => {},
    bumpPortfolioRefresh: () => {},
    depositAddress,
    editedSwapDrafts: { current: new Map() },
    effectiveTradeStatus: () => undefined,
    empty: false,
    handleInlineAction: () => {},
    historyLoading: false,
    loadPostSwapFollowUp: async () => {},
    loading: false,
    messages: [
      {
        id: 1,
        role: 'assistant',
        content: '你的持仓如下。',
        portfolio_card: { owner_id: 'addr_sol_9UWX1111', chain: 'solana' },
      },
    ],
    navigate: () => {},
    requestHistorySwapQuote: () => {},
    retryAssistantReply: () => {},
    sessionId: 'sess-1',
    setDepositOpen: (open) => {
      if (open) depositOpened += 1;
    },
    setMessages: () => {},
    statusCardIndexes: new Set(),
    submitMessage: async () => {},
    swapCardRefs: { current: new Map() },
    unresolvedTrade: undefined,
    updateTradeStatus: () => {},
  });

  const listView = await componentHarness(
    new URL('../src/components/chat/ChatMessageList.tsx', import.meta.url),
    'ChatMessageList',
    listImports,
    { controller: makeController('9UWX1111') },
    createBrowser(),
    [],
  );
  try {
    const card = listView.find((node) => node.type === 'portfolio-stub');
    assert.equal(typeof card.props.onDeposit, 'function');
    card.props.onDeposit();
    assert.equal(depositOpened, 1);

    await listView.update({ controller: makeController('') });
    const cardWithoutAddr = listView.find((node) => node.type === 'portfolio-stub');
    assert.equal(cardWithoutAddr.props.onDeposit, undefined);
  } finally {
    listView.unmount();
  }
});
