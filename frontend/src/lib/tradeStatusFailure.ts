export type TradeStatusStage =
  | 'quote'
  | 'prepare'
  | 'sign'
  | 'submit'
  | 'confirm'
  | 'reconcile'
  | 'unknown';

export type TradeStatusErrorCode =
  | 'USER_REJECTED'
  | 'WALLET_NOT_FOUND'
  | 'WALLET_LOCKED'
  | 'WALLET_TIMEOUT'
  | 'QUOTE_TIMEOUT'
  | 'PREPARE_TIMEOUT'
  | 'SIGNATURE_TIMEOUT'
  | 'INSUFFICIENT_INPUT_BALANCE'
  | 'INSUFFICIENT_NATIVE_FEE'
  | 'ORDER_EXPIRED'
  | 'TRANSACTION_EXPIRED'
  | 'SLIPPAGE_EXCEEDED'
  | 'SIMULATION_FAILED'
  | 'EXECUTION_STATUS_UNKNOWN'
  | 'CHAIN_TRANSACTION_FAILED'
  | 'TRADE_FAILED';

export interface TradeStatusFailure {
  errorCode: TradeStatusErrorCode;
  stage: TradeStatusStage;
}

const ACCEPTED_API_CODES = new Set<TradeStatusErrorCode>([
  'USER_REJECTED',
  'WALLET_NOT_FOUND',
  'WALLET_LOCKED',
  'WALLET_TIMEOUT',
  'QUOTE_TIMEOUT',
  'PREPARE_TIMEOUT',
  'SIGNATURE_TIMEOUT',
  'INSUFFICIENT_INPUT_BALANCE',
  'INSUFFICIENT_NATIVE_FEE',
  'ORDER_EXPIRED',
  'TRANSACTION_EXPIRED',
  'SLIPPAGE_EXCEEDED',
  'SIMULATION_FAILED',
  'EXECUTION_STATUS_UNKNOWN',
  'CHAIN_TRANSACTION_FAILED',
  'TRADE_FAILED',
]);

function stageForCode(code: TradeStatusErrorCode): TradeStatusStage {
  if (code === 'QUOTE_TIMEOUT') return 'quote';
  if (code === 'PREPARE_TIMEOUT' || code === 'ORDER_EXPIRED') return 'prepare';
  if (
    code === 'USER_REJECTED' ||
    code === 'WALLET_NOT_FOUND' ||
    code === 'WALLET_LOCKED' ||
    code === 'WALLET_TIMEOUT' ||
    code === 'SIGNATURE_TIMEOUT' ||
    code === 'SLIPPAGE_EXCEEDED' ||
    code === 'SIMULATION_FAILED'
  ) return 'sign';
  if (code === 'EXECUTION_STATUS_UNKNOWN') return 'reconcile';
  if (code === 'CHAIN_TRANSACTION_FAILED' || code === 'TRANSACTION_EXPIRED') return 'confirm';
  if (code === 'INSUFFICIENT_INPUT_BALANCE' || code === 'INSUFFICIENT_NATIVE_FEE') {
    return 'submit';
  }
  return 'unknown';
}

/**
 * Convert wallet/provider failures into the server's closed error vocabulary.
 * The caller may display its own fixed user copy, but must never upload raw
 * extension/provider error text into chat history or durable memory.
 */
export function classifyTradeStatusFailure(params: {
  apiCode?: string | null;
  message?: string | null;
}): TradeStatusFailure {
  const apiCode = String(params.apiCode || '').trim().toUpperCase();
  const apiAliases: Record<string, TradeStatusErrorCode> = {
    EXECUTE_TRANSPORT_ERROR: 'EXECUTION_STATUS_UNKNOWN',
    SIGNATURE_UNAVAILABLE: 'EXECUTION_STATUS_UNKNOWN',
    SIGNATURE_NOT_FOUND: 'EXECUTION_STATUS_UNKNOWN',
    UPSTREAM_TIMEOUT: 'QUOTE_TIMEOUT',
    INSUFFICIENT_SOL_RESERVE: 'INSUFFICIENT_INPUT_BALANCE',
  };
  const normalized = apiAliases[apiCode] || apiCode;
  if (ACCEPTED_API_CODES.has(normalized as TradeStatusErrorCode)) {
    const errorCode = normalized as TradeStatusErrorCode;
    return { errorCode, stage: stageForCode(errorCode) };
  }

  const message = String(params.message || '');
  let errorCode: TradeStatusErrorCode = 'TRADE_FAILED';
  if (/交易状态待确认|结果暂时未知|transaction status unknown/i.test(message)) {
    errorCode = 'EXECUTION_STATUS_UNKNOWN';
  } else if (/user rejected|rejected the request|denied|取消|拒绝|4001|user_rejected/i.test(message)) {
    errorCode = 'USER_REJECTED';
  } else if (/wallet_signature_timeout/i.test(message)) {
    errorCode = 'SIGNATURE_TIMEOUT';
  } else if (/wallet.*locked|locked wallet|钱包.*锁定/i.test(message)) {
    errorCode = 'WALLET_LOCKED';
  } else if (/wallet not found|未检测到.*钱包|no provider|signtransaction/i.test(message)) {
    errorCode = 'WALLET_NOT_FOUND';
  } else if (/prepared swap order expired|订单已过期|order expired/i.test(message)) {
    errorCode = 'ORDER_EXPIRED';
  } else if (/slippage|0x1771/i.test(message)) {
    errorCode = 'SLIPPAGE_EXCEEDED';
  } else if (/simulate|simulation failed|无法模拟/i.test(message)) {
    errorCode = 'SIMULATION_FAILED';
  } else if (/insufficient.*(?:gas|fee|lamports)|(?:gas|fee).*insufficient/i.test(message)) {
    errorCode = 'INSUFFICIENT_NATIVE_FEE';
  } else if (/insufficient|not enough|余额不足|funds/i.test(message)) {
    errorCode = 'INSUFFICIENT_INPUT_BALANCE';
  } else if (/链上交易已失败|transaction failed|execution failed/i.test(message)) {
    errorCode = 'CHAIN_TRANSACTION_FAILED';
  }
  return { errorCode, stage: stageForCode(errorCode) };
}
