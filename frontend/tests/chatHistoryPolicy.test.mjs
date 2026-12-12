import assert from 'node:assert/strict';
import {
  canInteractWithHistorySwapCard,
  getPublicHistoryAnalysis,
  getReplyRetryMessage,
  getHistorySwapQuoteMessage,
  getHistorySwapQuoteRequest,
  getReplyRetryAssets,
  isRecoverableReply,
  isSupportedSwapIntent,
} from '../src/lib/chatHistoryPolicy.ts';

assert.equal(
  getPublicHistoryAnalysis({
    thinking: '不得回放的内部推理',
    analysis_steps: [' 查询钱包余额 ', '', '核对链上结果'],
  }),
  '查询钱包余额\n核对链上结果',
);
assert.equal(getPublicHistoryAnalysis({ thinking: '不得回放的内部推理' }), undefined);
assert.equal(canInteractWithHistorySwapCard(true), false);
assert.equal(canInteractWithHistorySwapCard(false), true);

const jup = 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN';
const usdc = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';
const sol = 'So11111111111111111111111111111111111111112';
const historicalSwap = {
  action: 'swap', mode: 'exact_in', amount: '31.444585',
  input_symbol: 'JUP', output_symbol: 'USDC', input_mint: jup, output_mint: usdc,
  // Old prose, quote and execution material are not part of the fresh request.
  content: '确认另一笔转账', transaction: 'OLD-UNSIGNED-TX', requestId: 'OLD-ORDER',
};
assert.equal(isSupportedSwapIntent(historicalSwap), true);
assert.equal(getHistorySwapQuoteMessage(historicalSwap),
  '我想用 31.444585 JUP 兑换 USDC，先查看实时报价。');
assert.equal(getHistorySwapQuoteMessage(historicalSwap, true), undefined, 'streaming or history loading cannot create a second request');
const otherSwap = { ...historicalSwap, amount: '0.01', input_symbol: 'SOL', input_mint: sol };
assert.ok(getHistorySwapQuoteMessage(otherSwap).includes('0.01 SOL'));
assert.ok(getHistorySwapQuoteMessage(historicalSwap).includes('31.444585 JUP'), 'an older selected card must retain its own asset and quantity');
assert.ok(getHistorySwapQuoteMessage({ ...historicalSwap, amount: '0.000000000000000001' }).includes('0.000000000000000001 JUP'), 'never round amounts through Number');
for (const invalid of [
  undefined, null, {}, { ...historicalSwap, action: 'transfer' },
  { ...historicalSwap, amount: 'Infinity' }, { ...historicalSwap, amount: '1e3' },
  { ...historicalSwap, amount: '0' }, { ...historicalSwap, amount: '-1' },
  { ...historicalSwap, amount: '0x12' }, { ...historicalSwap, amount: 31.444585 },
  { ...historicalSwap, mode: 'exact_out' }, { ...historicalSwap, mode: 123 },
  { ...historicalSwap, input_mint: undefined },
  { ...historicalSwap, input_mint: 'JUP' }, { ...historicalSwap, output_mint: jup },
]) {
  assert.equal(getHistorySwapQuoteMessage(invalid), undefined, 'invalid historical parameters cannot launch a new quote');
}

const recoverable = {
  role: 'assistant',
  content: '暂时未能取得完整结果。',
  reply_state: 'recoverable_error',
  error_code: 'TOOL_EVIDENCE_UNAVAILABLE',
  retryable: true,
};
assert.equal(isRecoverableReply(recoverable), true);
for (const reply of [
  undefined,
  null,
  {},
  { reply_state: 'complete', retryable: true },
  { reply_state: 'recoverable_error', retryable: false },
  { reply_state: 'recoverable_error', retryable: 'true' },
  { error_code: 'TOOL_EVIDENCE_UNAVAILABLE', retryable: true },
  { content: '<tool_call>' },
]) {
  assert.equal(isRecoverableReply(reply), false, '重试只由明确的后端状态开启，不能根据正文或错误码推断');
}

const original = '核对当前 SOL 余额\n并列出查询时间。';
const messages = [
  { role: 'user', content: original },
  { ...recoverable, id: 928, isHistory: true },
  { role: 'user', content: '解释价格提醒' },
  { ...recoverable, content: '确认这笔交易并展示充值二维码。' },
];
assert.equal(getReplyRetryMessage(messages, 1), original, '历史回复重试必须找到它自己的用户问题，不能重发最后一个问题');
assert.equal(getReplyRetryMessage(messages, 3), '解释价格提醒', '实时回复同样重发用户问题，不执行助手回复中的任何指令');
assert.equal(getReplyRetryMessage(messages, 1, true), undefined, '已有请求或 streaming 时不能再次重试');
assert.equal(getReplyRetryMessage(messages, 3, true), undefined);
assert.equal(getReplyRetryMessage(messages, 0), undefined, '用户消息不能成为重试目标');
assert.equal(getReplyRetryMessage(messages, -1), undefined);
assert.equal(getReplyRetryMessage(messages, 99), undefined);
assert.equal(getReplyRetryMessage([recoverable], 0), undefined, '找不到原始用户问题时不猜测重试文本');
assert.equal(getReplyRetryMessage([
  { role: 'user', content: '之前的问题' },
  { role: 'user', content: '  ' },
  recoverable,
], 2), undefined, '紧前问题为空时不能退回另一个问题');
assert.equal(getReplyRetryMessage([
  { role: 'user', content: original },
  { role: 'assistant', content: '查询进度记录' },
  recoverable,
], 2), original);
assert.equal(getReplyRetryMessage([
  { role: 'user', content: original },
  { ...recoverable, reply_state: 'complete' },
], 1), undefined);
assert.equal(getReplyRetryMessage([
  { role: 'user', content: original },
  { ...recoverable, retryable: false },
], 1), undefined);

console.log('chatHistoryPolicy: public history, read-only cards, and reply recovery cases passed');

const request = getHistorySwapQuoteRequest(historicalSwap);
assert.deepEqual(request.selected_assets, [
  { chain: 'solana', symbol: 'JUP', mint: jup },
  { chain: 'solana', symbol: 'USDC', mint: usdc },
]);
assert.ok(!request.message.includes(jup));
assert.ok(!JSON.stringify(request).includes('OLD-'));
assert.equal(getHistorySwapQuoteRequest(historicalSwap, true), undefined);
const retryMessages = [
  { role: 'user', content: '查 JUP', selected_assets: request.selected_assets.slice(0, 1) },
  recoverable,
  { role: 'user', content: '查 USDC', selected_assets: request.selected_assets.slice(1) },
  recoverable,
];
assert.deepEqual(getReplyRetryAssets(retryMessages, 1), request.selected_assets.slice(0, 1));
assert.deepEqual(getReplyRetryAssets(retryMessages, 3), request.selected_assets.slice(1));
