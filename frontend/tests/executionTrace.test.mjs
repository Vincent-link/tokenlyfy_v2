import assert from 'node:assert/strict';
import test from 'node:test';
import {
  formatThinkingDuration,
  parseExecutionTraceSteps,
  parseThinkingSteps,
  summarizeThinkingSteps,
} from '../src/lib/executionTrace.ts';

test('parseExecutionTraceSteps returns empty array for null, undefined, empty, and whitespace', () => {
  for (const input of [null, undefined, '', '   ', '\n\r\n\t  \n']) {
    assert.deepEqual(parseExecutionTraceSteps(input), []);
  }
});

test('parseExecutionTraceSteps splits LF and CRLF lines and ignores blank lines', () => {
  const input = '  第一步 · 拉取余额 \n\n\r\n第二步 · 核对费用\r\n   \r\n第三步 · 生成结论  ';
  assert.deepEqual(parseExecutionTraceSteps(input), [
    { title: '第一步', detail: '拉取余额' },
    { title: '第二步', detail: '核对费用' },
    { title: '第三步', detail: '生成结论' },
  ]);
});

test('parseExecutionTraceSteps splits only on the first " · " occurrence', () => {
  const input = '校验资产 · SOL · USDC · JUP 持仓分布';
  assert.deepEqual(parseExecutionTraceSteps(input), [
    { title: '校验资产', detail: 'SOL · USDC · JUP 持仓分布' },
  ]);
});

test('parseExecutionTraceSteps keeps lines without " · " or with empty left/right side as title-only steps', () => {
  const input = [
    '仅标题步骤',
    '右侧为空 ·   ',
    '   · 左侧为空',
    '正常步骤 · 包含详情',
  ].join('\n');
  assert.deepEqual(parseExecutionTraceSteps(input), [
    { title: '仅标题步骤' },
    { title: '右侧为空 ·' },
    { title: '· 左侧为空' },
    { title: '正常步骤', detail: '包含详情' },
  ]);
});

test('parseThinkingSteps extracts tool durations and classifies streaming vs completed states', () => {
  const steps = parseThinkingSteps(
    [
      'Flash 语义解析 · 已识别意图',
      '钱包余额工具 · 查询完成（0.4 秒）',
      '资产发现工具 · 实时查询超时，改用已同步数据继续',
      '技术检查工具 · 正在查询',
    ],
    { isStreaming: true },
  );
  assert.deepEqual(steps, [
    { title: 'Flash 语义解析', detail: '已识别意图', state: 'done' },
    { title: '钱包余额工具', detail: '查询完成', duration: '0.4s', state: 'done' },
    { title: '资产发现工具', detail: '实时查询超时，改用已同步数据继续', state: 'warning' },
    { title: '技术检查工具', detail: '正在查询', state: 'active' },
  ]);

  const completedSteps = parseThinkingSteps(
    '钱包余额工具 · 查询完成（0.4 秒）\n结果校验 · 核对数据前提',
    { isStreaming: false },
  );
  assert.deepEqual(completedSteps, [
    { title: '钱包余额工具', detail: '查询完成', duration: '0.4s', state: 'done' },
    { title: '结果校验', detail: '核对数据前提', state: 'done' },
  ]);
});

test('summarizeThinkingSteps preserves short chains and highlights key milestones for long chains', () => {
  assert.equal(
    summarizeThinkingSteps([
      { title: '租金核查' },
      { title: '时段对比' },
      { title: '路径评估' },
    ]),
    '租金核查 → 时段对比 → 路径评估',
  );

  assert.equal(
    summarizeThinkingSteps([
      { title: 'Flash 语义解析' },
      { title: '会话上下文' },
      { title: '钱包余额工具' },
      { title: '回答生成' },
      { title: '结果校验' },
      { title: '后续建议' },
    ]),
    'Flash 语义解析 → 钱包余额工具 → 结果校验',
  );
});

test('formatThinkingDuration formats sub-second, multi-second, and minute durations cleanly', () => {
  assert.equal(formatThinkingDuration(undefined), undefined);
  assert.equal(formatThinkingDuration(50), undefined);
  assert.equal(formatThinkingDuration(420), '0.4 秒');
  assert.equal(formatThinkingDuration(3250), '3.3 秒');
  assert.equal(formatThinkingDuration(14_600), '15 秒');
  assert.equal(formatThinkingDuration(72_000), '1 分 12 秒');
});

test('parseThinkingSteps and summarizeThinkingSteps classify English execution steps cleanly', () => {
  const steps = parseThinkingSteps(
    [
      'Intent Recognition · Required on-chain data identified',
      'Wallet Balance Tool · Fetching latest balance',
      'Answer Generation · Organizing results',
      'Result Verification · Completed (0.4s)',
      'Follow-up Suggestions · Timed out',
    ],
    { isStreaming: true },
  );
  assert.deepEqual(steps, [
    { title: 'Intent Recognition', detail: 'Required on-chain data identified', state: 'done' },
    { title: 'Wallet Balance Tool', detail: 'Fetching latest balance', state: 'active' },
    { title: 'Answer Generation', detail: 'Organizing results', state: 'active' },
    { title: 'Result Verification', detail: 'Completed', duration: '0.4s', state: 'done' },
    { title: 'Follow-up Suggestions', detail: 'Timed out', state: 'warning' },
  ]);
  assert.equal(
    summarizeThinkingSteps([
      { title: 'Semantic Parsing' },
      { title: 'Session Context' },
      { title: 'Wallet Balance Tool' },
      { title: 'Answer Generation' },
      { title: 'Result Verification' },
      { title: 'Follow-up Suggestions' },
    ]),
    'Semantic Parsing → Wallet Balance Tool → Result Verification',
  );
});
