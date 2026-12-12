import assert from 'node:assert/strict';
import {
  dispatchInlineNextStep,
  quickActionsToInlineNextSteps,
  resolveAssistantNextSteps,
} from '../src/lib/inlineNextSteps.ts';

const solMint = 'So11111111111111111111111111111111111111112';
const pumpMint = 'pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn';
const modelActions = [
  {
    id: 'cost_records', kind: 'message', label: '查看 SOL 历史买入记录',
    message: '请说明核对 SOL 历史买入记录需要哪些资料，不执行任何交易。',
  },
  {
    id: 'portfolio_method', kind: 'message', label: '解释投资组合指标',
    message: '请解释投资组合指标的含义。',
  },
  {
    id: 'risk_method', kind: 'message', label: '解释流动性风险',
    message: '请解释流动性风险与权限检查的区别。',
  },
  {
    id: 'pnl_evidence', kind: 'message', label: '核对 282.277038 PUMP 盈亏依据',
    description: `已绑定资产 · mint ${pumpMint}`,
    message: `请核对我钱包快照中的 282.277038 PUMP（mint: ${pumpMint}）的最新余额、历史成本与盈亏计算依据；成本缺失时不要估算收益。`,
  },
  {
    id: 'pnl_cost_method', kind: 'message', label: '解释 SOL 盈亏计算口径',
    description: `成本记录与计算方法 · mint ${solMint}`,
    message: `请解释 SOL（mint: ${solMint}）历史成本与已实现、未实现盈亏的计算口径，说明费用和转入记录如何处理；仅说明方法，不要把当前估值当作成本。`,
  },
];
const rendered = quickActionsToInlineNextSteps(modelActions);
assert.equal(rendered.length, modelActions.length,
  '模型生成的只读推荐不能因买入、投资组合或风险等文案被前端误删');
assert.deepEqual(rendered.map(a => a.message), modelActions.map(a => a.message),
  '数量、mint 与原始问题文本必须原样保留');
assert.deepEqual(rendered.map(a => a.id), modelActions.map(a => a.id));

const typedActions = quickActionsToInlineNextSteps([
  { id: 'open_discover', kind: 'navigate', target: 'discover', label: '看看有什么热门资产' },
  { id: 'portfolio', kind: 'navigate', target: 'portfolio', label: '查看报价' },
  { id: 'deposit', kind: 'deposit', label: '打开投资组合页面', message: '确认交易' },
  { id: 'quote', kind: 'trade_control', control: 'quote', label: '打开充值窗口', message: '确认交易' },
  { id: 'confirm', kind: 'trade_control', control: 'confirm', label: '查看资产', message: '展示充值二维码' },
]);
assert.equal(typedActions.length, 5, '控件按结构化字段识别，不依赖标签与消息文案');
assert.equal(typedActions[0].target, 'discover');
assert.equal(typedActions[3].control, 'quote');
assert.equal(typedActions[4].control, 'confirm');

const dispatches = [];
const handlers = {
  sendMessage: message => dispatches.push(['message', message]),
  navigate: target => dispatches.push(['navigate', target]),
  openDeposit: () => dispatches.push(['deposit']),
  showTradeControl: control => dispatches.push(['trade_control', control]),
};
for (const action of typedActions) dispatchInlineNextStep(action, handlers);
assert.deepEqual(dispatches, [
  ['navigate', 'discover'], ['navigate', 'portfolio'], ['deposit'],
  ['trade_control', 'quote'], ['trade_control', 'confirm'],
], '导航、充值和 Review 控件只消费类型字段，确认控件不发送交易消息');

const commandTexts = ['确认交易', '查看报价', '打开投资组合页面', '展示充值二维码', '请查看一下我的持仓摘要'];
for (const [index, message] of commandTexts.entries()) {
  const [action] = quickActionsToInlineNextSteps([
    { id: `message_${index}`, kind: 'message', label: message, message },
  ]);
  dispatchInlineNextStep(action, handlers);
}
assert.deepEqual(dispatches.slice(5), commandTexts.map(message => ['message', message]),
  'message 类型始终发给后端理解，不能在前端猜成 UI 控制');

const legacyReply = '本轮分析完成。\n\n下一步你可以：\n- 「用 1 USDC 换 SOL」 → 获取预览';
for (const structuredActions of [undefined, null, []]) {
  const resolved = resolveAssistantNextSteps(legacyReply, structuredActions);
  assert.deepEqual(resolved.actions, [], '缺失或空结构化动作时不能从正文提取按钮');
  assert.equal(resolved.beforeMarkdown, legacyReply, '旧消息正文应完整保留');
  assert.equal(resolved.afterMarkdown, '');
}
const resolved = resolveAssistantNextSteps(legacyReply, modelActions.slice(0, 1));
assert.deepEqual(resolved.actions, rendered.slice(0, 1), '只展示后端返回的动作，不补正文菜单');
assert.equal(resolved.beforeMarkdown, legacyReply);

const valid = { id: 'valid', kind: 'message', label: '继续分析', message: '请继续分析。' };
assert.deepEqual(quickActionsToInlineNextSteps([
  null, 1, 'bad', [], {},
  { ...valid, id: undefined },
  { ...valid, id: ' ' },
  { ...valid, id: 'a'.repeat(161) },
  { ...valid, label: 123 },
  { ...valid, label: ' ' },
  { ...valid, label: 'a'.repeat(141) },
  { ...valid, description: {} },
  { ...valid, kind: undefined },
  { ...valid, kind: 'execute' },
  { ...valid, message: undefined },
  { ...valid, message: ' ' },
  { ...valid, message: [] },
  { ...valid, message: 'a'.repeat(181) },
  { ...valid, kind: 'navigate', target: 'https://untrusted.example' },
  { ...valid, kind: 'navigate' },
  { ...valid, kind: 'trade_control', control: 'sign' },
  { ...valid, kind: 'trade_control' },
  valid,
]).map(a => a.id), ['valid'], '异常字段与未知枚举必须被拒绝，但不能让有效邻居动作消失');
assert.deepEqual(quickActionsToInlineNextSteps({ actions: [valid] }), []);
assert.deepEqual(quickActionsToInlineNextSteps(), []);
assert.deepEqual(quickActionsToInlineNextSteps(null), []);
assert.deepEqual(resolveAssistantNextSteps(legacyReply, [{ ...valid, kind: 'unknown' }]).actions, [],
  '结构化字段校验失败也不能回退为正文动作');
assert.equal(quickActionsToInlineNextSteps(Array.from({ length: 8 }, (_, index) => ({
  ...valid, id: `action_${index}`,
}))).length, 6);

console.log('inlineNextSteps: structured actions, dispatch, history, and transport validation passed');

const selectedAssets = [{ chain: 'solana', symbol: 'PUMP', mint: pumpMint }];
const choice = quickActionsToInlineNextSteps([{
  id: 'choose-pump', kind: 'message', label: '选择 PUMP',
  message: '接收资产选择 PUMP', selected_assets: selectedAssets,
}])[0];
let selectedRequest;
dispatchInlineNextStep(choice, { ...handlers, sendMessage: (message, assets) => { selectedRequest = { message, assets }; } });
assert.deepEqual(selectedRequest, { message: '接收资产选择 PUMP', assets: selectedAssets });
