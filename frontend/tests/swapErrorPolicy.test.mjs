import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import {
  friendlySwapApiError,
  friendlySwapRawProviderError,
  swapQuoteRefreshLabel,
} from '../src/lib/swapErrorPolicy.ts';
import { classifyTradeStatusFailure } from '../src/lib/tradeStatusFailure.ts';

assert.equal(
  friendlySwapApiError('JUPITER_QUOTES_UNAVAILABLE', 'Failed to get quotes'),
  'Jupiter 暂时无法为这笔兑换生成可执行报价，当前报价已失效。请稍后重新获取报价。',
);
assert.equal(
  friendlySwapApiError('UPSTREAM_ERROR', 'internal provider detail'),
  'Jupiter 服务暂时不可用，当前报价已失效。请稍后重新获取报价。',
);
assert.equal(
  friendlySwapApiError('INSUFFICIENT_SOL_RESERVE', 'ignored', {
    requested: '0.01',
    available: '0.012961986',
  }),
  '当前可用 0.012961986 SOL，不足以同时支付 0.01 SOL 的兑换、网络费和可能的代币账户创建费。请降低支付数量或充值 SOL 后重新报价。',
);
assert.equal(
  friendlySwapRawProviderError('Failed to get quotes'),
  'Jupiter 暂时无法为这笔兑换生成可执行报价，当前报价已失效。请稍后重新获取报价。',
  'older backends must not leak raw Jupiter English into the UI',
);
assert.equal(friendlySwapRawProviderError('unrelated'), null);

const accountSetup = { route_reason: 'account_setup' };
assert.match(friendlySwapApiError('TRANSACTION_ROUTE_UNSUPPORTED', 'PRIVATE', accountSetup), /账户创建或管理方式/);
assert.doesNotMatch(friendlySwapApiError('TRANSACTION_ROUTE_UNSUPPORTED', 'PRIVATE', accountSetup), /请重新获取报价|充值/);
assert.match(friendlySwapApiError('TRANSACTION_ROUTE_UNSUPPORTED', 'PRIVATE'), /反复刷新不保证可用/);
assert.doesNotMatch(friendlySwapApiError('TRANSACTION_ROUTE_UNSUPPORTED', 'PRIVATE', { route_reason: 'PRIVATE' }), /PRIVATE/);
assert.match(friendlySwapApiError('MISSING_TOKEN_ACCOUNT', ''), /仅充值 SOL 不会创建代币账户/);
assert.equal(swapQuoteRefreshLabel('TRANSACTION_ROUTE_UNSUPPORTED', accountSetup), '重新检查路线');
assert.equal(swapQuoteRefreshLabel('TRANSACTION_ROUTE_UNSUPPORTED', { route_reason: 'native_sol' }), '更新参考报价');
assert.equal(swapQuoteRefreshLabel('MISSING_TOKEN_ACCOUNT'), '重新检查账户与路线');
assert.equal(swapQuoteRefreshLabel('UPSTREAM_TIMEOUT'), '重新获取报价');
assert.equal(swapQuoteRefreshLabel(null, undefined, '刷新报价'), '刷新报价');
assert.match(friendlySwapApiError('INSUFFICIENT_SOL_RESERVE', '', {
  requested: '0', available: '0.001', required_estimate: '0.00149364', can_adjust_amount: false,
}), /交易前需要 0.00149364 SOL.*租金即使随后退回.*请充值 SOL/);
assert.match(friendlySwapApiError('NETWORK_FEE_LIMIT_EXCEEDED', 'PRIVATE'), /网络费超过系统上限/);
assert.doesNotMatch(friendlySwapApiError('NETWORK_FEE_LIMIT_EXCEEDED', 'PRIVATE'), /PRIVATE|充值/);

for (const [code, expected] of [
  ['TRADING_DISABLED', '服务端已暂停 Solana 报价与交易，需要恢复服务后再试。'],
  ['PREPARE_DISABLED', '服务端暂未开放报价与交易准备，需要恢复服务后再试。'],
  ['SUBMIT_DISABLED', '当前仅开放报价，交易提交暂未开放。'],
  ['SEMANTIC_VALIDATION_UNAVAILABLE', '当前版本的交易安全校验尚未完成，仅可查看报价，暂不能签名提交。'],
  ['AUTH_UNAVAILABLE', '服务端暂时无法校验登录状态，请稍后重试。'],
]) {
  assert.equal(friendlySwapApiError(code, 'PRIVATE-PROVIDER-DETAIL'), expected);
}

assert.deepEqual(
  classifyTradeStatusFailure({ message: 'User rejected the request' }),
  { errorCode: 'USER_REJECTED', stage: 'sign' },
);
assert.deepEqual(
  classifyTradeStatusFailure({ message: '交易状态待确认（requestId: private-value）' }),
  { errorCode: 'EXECUTION_STATUS_UNKNOWN', stage: 'reconcile' },
);
assert.deepEqual(
  classifyTradeStatusFailure({ apiCode: 'INSUFFICIENT_NATIVE_FEE', message: 'ignored' }),
  { errorCode: 'INSUFFICIENT_NATIVE_FEE', stage: 'submit' },
);
assert.deepEqual(
  classifyTradeStatusFailure({ apiCode: 'PRIVATE_PROVIDER_DIAGNOSTIC', message: 'secret' }),
  { errorCode: 'TRADE_FAILED', stage: 'unknown' },
  'unknown provider codes must fail closed',
);

const swapSource = await readFile(new URL('../src/api/swap.ts', import.meta.url), 'utf8');
assert.match(
  swapSource,
  /return '交易暂时无法完成。请检查钱包与网络状态，刷新报价后重试。'/,
  'unknown wallet/provider errors must use fixed copy',
);
assert.doesNotMatch(
  swapSource,
  /return raw \|\| '交易失败/,
  'unknown provider text must not be reflected into the UI',
);

const chatApiSource = await readFile(new URL('../src/api/chat.ts', import.meta.url), 'utf8');
const postStatusSource = chatApiSource.slice(chatApiSource.indexOf('export function postTradeStatus'));
assert.match(postStatusSource, /error_code:\s*params\.errorCode/);
assert.doesNotMatch(postStatusSource, /error:\s*params\.error/);

console.log('swapErrorPolicy: structured and raw-provider mappings passed');
