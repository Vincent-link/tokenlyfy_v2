export type SwapErrorDetails = Record<string, unknown> | undefined;

const ROUTE_LIMIT_MESSAGES = new Map([
  ['native_sol', '这条路线的 SOL 账户处理方式暂未支持，仅可查看参考报价。可重新检查其他路线。'],
  ['token_program', '这笔交易包含尚未支持的代币扩展或账户类型，仅可查看参考报价。需要补齐对应校验后才能交易。'],
  ['referral_fee', '当前配置的推荐费用路线尚未支持签名，仅可查看参考报价。需要服务端调整或补齐支持。'],
  ['router', 'Jupiter 返回了当前版本尚未支持的交易路线。仅可查看参考报价；路线变化后可重新检查。'],
  ['swap_mode', 'Jupiter 返回的交易模式尚未支持签名。仅可查看参考报价；路线变化后可重新检查。'],
  ['transaction_version', '这条路线的交易格式尚未支持签名。仅可查看参考报价；路线变化后可重新检查。'],
  ['route_instruction', '这条路线使用的兑换指令尚未支持签名。仅可查看参考报价；路线变化后可重新检查。'],
  ['dex_variant', '这条路线经过了当前版本尚未支持的交易池类型。仅可查看参考报价；路线变化后可重新检查。'],
  ['account_setup', '这条路线的账户创建或管理方式暂未支持。仅可查看参考报价；路线或账户条件变化后可重新检查。'],
  ['extra_instruction', '这条路线包含当前版本尚未支持的额外交易步骤。仅可查看参考报价；路线变化后可重新检查。'],
]);

export function swapQuoteRefreshLabel(
  code: string | null | undefined,
  details?: SwapErrorDetails,
  fallback = '重新获取报价',
): string {
  if (code === 'MISSING_TOKEN_ACCOUNT') return '重新检查账户与路线';
  if (code !== 'TRANSACTION_ROUTE_UNSUPPORTED') return fallback;
  return ['native_sol', 'token_program', 'referral_fee'].includes(String(details?.route_reason))
    ? '更新参考报价'
    : '重新检查路线';
}

function detailText(details: SwapErrorDetails, key: string, fallback = '—'): string {
  const value = details?.[key];
  return value == null || value === '' ? fallback : String(value);
}

/**
 * Stable API-code to user-copy mapping. Provider messages are deliberately not
 * rendered directly: Jupiter may return terse English diagnostics that do not
 * describe which stage failed or whether an earlier preview is still usable.
 */
export function friendlySwapApiError(
  code: string | undefined,
  rawMessage: string,
  details?: SwapErrorDetails,
): string | null {
  if (code === 'TRADING_DISABLED') {
    return '服务端已暂停 Solana 报价与交易，需要恢复服务后再试。';
  }
  if (code === 'PREPARE_DISABLED') {
    return '服务端暂未开放报价与交易准备，需要恢复服务后再试。';
  }
  if (code === 'SUBMIT_DISABLED') {
    return '当前仅开放报价，交易提交暂未开放。';
  }
  if (code === 'SEMANTIC_VALIDATION_UNAVAILABLE') {
    return '当前版本的交易安全校验尚未完成，仅可查看报价，暂不能签名提交。';
  }
  if (code === 'SUBMISSION_UNAVAILABLE') {
    return '暂时无法确认交易提交是否可用，请刷新报价后再试。';
  }
  if (code === 'SUBMISSION_WALLET_REQUIRED') {
    return '连接钱包后才能检查这条路线是否可交易，当前报价仅供参考。';
  }
  if (code === 'TRANSACTION_ROUTE_UNSUPPORTED') {
    return ROUTE_LIMIT_MESSAGES.get(String(details?.route_reason))
      || '当前版本暂不支持这条交易路线，报价仅供参考。反复刷新不保证可用，需要路线变化或补齐相应交易支持。';
  }
  if (code === 'TRANSACTION_POLICY_REJECTED') {
    return '交易内容未通过校验，当前不能准备或签名。请重新获取报价。';
  }
  if (code === 'NETWORK_FEE_LIMIT_EXCEEDED') {
    return '这条路线的网络费超过系统上限，暂不能准备或签名。请稍后刷新报价，等待费用下降。';
  }
  if (code === 'TRANSACTION_SIMULATION_FAILED') {
    return '链上模拟未通过，可能是报价已变化。请刷新报价后重试。';
  }
  if (code === 'TRANSACTION_REVIEW_EXPIRED') {
    return '已审核的交易已过期，请重新准备最新交易。';
  }
  if (code === 'WALLET_TRADING_HALTED') {
    return '上一笔交易的链上结果核对异常，已暂停该钱包的后续交易，需要先核对交易记录。';
  }
  if (code === 'RECONCILE_DISABLED') {
    return '交易状态核对服务暂时停用，请稍后核对，避免重复提交。';
  }
  if (code === 'AUTH_UNAVAILABLE') {
    return '服务端暂时无法校验登录状态，请稍后重试。';
  }
  if (code === 'AUTH_REQUIRED' || code === 'AUTH_EXPIRED') {
    return '登录已过期或尚未登录，请重新使用钱包签名登录。';
  }
  if (code === 'INSUFFICIENT_INPUT_BALANCE') {
    const asset = detailText(details, 'asset', '输入资产');
    const requested = detailText(details, 'requested');
    const available = detailText(details, 'available');
    if (asset.toUpperCase() === 'SOL' && requested !== '—' && available !== '—') {
      return `SOL 可用余额不足以同时覆盖 ${requested} SOL 的兑换与本次交易费用；当前可用 ${available} SOL。请降低支付数量或充值 SOL。`;
    }
    return `${asset} 余额不足：需要 ${requested}，当前可用 ${available}。`;
  }
  if (code === 'INSUFFICIENT_SOL_RESERVE') {
    const requested = detailText(details, 'requested');
    const available = detailText(details, 'available');
    const required = detailText(details, 'required_estimate');
    if (required !== '—') {
      return `交易前需要 ${required} SOL（含支付数量、网络费和账户租金），当前可用 ${available} SOL。租金即使随后退回，也需要提前预留。${details?.can_adjust_amount === false ? '请充值 SOL 后重新报价。' : '请降低支付数量或充值 SOL 后重新报价。'}`;
    }
    return `当前可用 ${available} SOL，不足以同时支付 ${requested} SOL 的兑换、网络费和可能的代币账户创建费。请降低支付数量或充值 SOL 后重新报价。`;
  }
  if (code === 'INSUFFICIENT_NATIVE_FEE') {
    return '输入资产余额足够，但 SOL 不足以支付本次网络费。请充值 SOL 后重新检测余额。';
  }
  if (code === 'UPSTREAM_RATE_LIMITED' || code === 'RATE_LIMITED') {
    return 'Jupiter 当前请求较多，请稍等几秒后重新获取报价。';
  }
  if (code === 'UPSTREAM_TIMEOUT') {
    return 'Jupiter 响应超时，当前报价已失效。请检查网络后重新获取报价。';
  }
  if (code === 'JUPITER_QUOTES_UNAVAILABLE' || code === 'QUOTE_UNAVAILABLE') {
    return 'Jupiter 暂时无法为这笔兑换生成可执行报价，当前报价已失效。请稍后重新获取报价。';
  }
  if (
    code === 'JUPITER_ORDER_REJECTED' ||
    code === 'TRANSACTION_NOT_READY' ||
    code === 'TRANSACTION_BUILD_FAILED'
  ) {
    return 'Jupiter 未能生成待签名交易，当前报价已失效。请重新获取报价后再试。';
  }
  if (code === 'MISSING_TOKEN_ACCOUNT') {
    return '当前钱包缺少交易所需的代币账户。需要支持账户创建的路线或补齐账户后再检查；仅充值 SOL 不会创建代币账户。';
  }
  if (code === 'BELOW_GASLESS_MINIMUM') {
    return '交易金额低于 Jupiter 的免 Gas 最低金额，请提高支付数量或改用钱包支付网络费。';
  }
  if (code === 'UPSTREAM_ERROR') {
    return 'Jupiter 服务暂时不可用，当前报价已失效。请稍后重新获取报价。';
  }
  if (code === 'AMOUNT_INVALID') return rawMessage;
  return null;
}

/** Browser/network fallbacks for deployments that have not yet returned a code. */
export function friendlySwapRawProviderError(rawMessage: string): string | null {
  if (/failed to get quotes|could not find any route|no (?:swap )?route/i.test(rawMessage)) {
    return 'Jupiter 暂时无法为这笔兑换生成可执行报价，当前报价已失效。请稍后重新获取报价。';
  }
  if (/failed to fetch|networkerror|network request failed|load failed/i.test(rawMessage)) {
    return '网络连接失败，当前报价已失效。请检查网络后重新获取报价。';
  }
  return null;
}
