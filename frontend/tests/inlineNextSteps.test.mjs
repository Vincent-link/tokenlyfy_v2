import assert from 'node:assert/strict';
import {
  classifyInlinePortfolioControl,
  classifyInlineTradeControl,
  parseInlineNextSteps,
} from '../src/lib/inlineNextSteps.ts';

const screenshotCase = `## 总结

CATE 是高波动新资产。

---

**下一步你可以：**

- 说「对比 CATE 和 BOME」 → 横向比较两个 meme 币
- 说「BOME 风险检查」 → 对另一个候选深挖
- 说「用 5 USDT 换 SOL」 → 顺便补 Gas
- 说「展示充值二维码」 → 外部转入 SOL
`;

const parsed = parseInlineNextSteps(screenshotCase);
assert.ok(parsed);
assert.equal(parsed.actions.length, 4);
assert.equal(parsed.actions[0].message, '对比 CATE 和 BOME');
assert.equal(parsed.actions[0].description, '横向比较两个 meme 币');
assert.equal(parsed.actions[3].message, '展示充值二维码');
assert.match(parsed.beforeMarkdown, /CATE 是高波动新资产/);
assert.doesNotMatch(parsed.beforeMarkdown, /下一步你可以/);

assert.equal(
  parseInlineNextSteps('- 流动性不足\n- 不要授权未知合约'),
  null,
  '普通风险列表不能变成操作按钮',
);

const numbered = parseInlineNextSteps(`下一步建议：
1. 查看投资组合 → 检查余额
2. 用 0.01 SOL 换 USDC → 先报价`);
assert.ok(numbered);
assert.deepEqual(numbered.actions.map((item) => item.message), [
  '查看投资组合',
  '用 0.01 SOL 换 USDC',
]);

assert.equal(classifyInlineTradeControl('查看报价'), 'quote');
assert.equal(classifyInlineTradeControl('刷新这笔交易的报价'), 'quote');
assert.equal(classifyInlineTradeControl('确认这笔交易'), 'confirm');
assert.equal(classifyInlineTradeControl('执行当前订单'), 'confirm');
assert.equal(classifyInlineTradeControl('解释一下报价'), null);

assert.equal(classifyInlinePortfolioControl('查看投资组合'), 'show_in_chat');
assert.equal(classifyInlinePortfolioControl('请查看一下我的持仓摘要'), 'show_in_chat');
assert.equal(classifyInlinePortfolioControl('打开投资组合页面'), 'open_page');
assert.equal(classifyInlinePortfolioControl('进入我的持仓页面'), 'open_page');

const conversational = parseInlineNextSteps(`ACT 当前价格距离提醒线较远。

需要我现在再帮您做点别的吗？比如：

- 说「查一下 ACT 现在还能不能安全交易」 → 我再做一次完整风险检查
- 说「把我的 ACT 全部换成 SOL」 → 生成卖出报价预览`);
assert.ok(conversational);
assert.equal(conversational.actions.length, 2);
assert.equal(conversational.actions[0].message, '查一下 ACT 现在还能不能安全交易');
assert.equal(conversational.actions[1].message, '把我的 ACT 全部换成 SOL');
assert.doesNotMatch(conversational.beforeMarkdown, /需要我现在/);

const alertChoices = parseInlineNextSteps(`可以设置提醒。PUMP 当前参考价为 $0.0027。

**下一步你可以：**

- 「PUMP 跌破 $0.002565 提醒我」 → 较当前价回调约 5%
- 「PUMP 跌破 $0.00243 提醒我」 → 较当前价回调约 10%
- 「PUMP 跌破 $0.00216 提醒我」 → 较当前价回调约 20%`);
assert.ok(alertChoices);
assert.deepEqual(alertChoices.actions.map((item) => item.message), [
  'PUMP 跌破 $0.002565 提醒我',
  'PUMP 跌破 $0.00243 提醒我',
  'PUMP 跌破 $0.00216 提醒我',
]);

console.log('inlineNextSteps: 14 cases passed');
