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
  return {
    'react-markdown': {
      __esModule: true,
      default: ({ children }) => ({ type: 'markdown', props: { children } }),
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
