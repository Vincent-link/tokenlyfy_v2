import type { ChatTradeStatusPayload } from '../api/chat';
import type { JupiterIntent } from '../api/swap';
import type { DraftStorage } from './swapDraftPersistence';

export class SwapExecutionPendingError extends Error {
  readonly requestId: string;
  readonly signature: string | null;

  constructor(requestId: string, signature?: string | null) {
    super('交易状态待确认，请查询原交易状态，勿重复提交');
    this.name = 'SwapExecutionPendingError';
    this.requestId = requestId;
    this.signature = signature || null;
  }
}

export class SwapExecutionFailedError extends Error {
  constructor() {
    super('链上交易已失败，请核对后重新报价');
    this.name = 'SwapExecutionFailedError';
  }
}

export class SwapOrderExpiredError extends Error {
  readonly code: 'ORDER_EXPIRED' | 'TRANSACTION_EXPIRED';
  constructor(submitted = false) {
    super(submitted ? '交易已过期，链上未找到成交记录，本次兑换未完成。可以重新获取报价。' : 'Prepared swap order expired');
    this.name = 'SwapOrderExpiredError';
    this.code = submitted ? 'TRANSACTION_EXPIRED' : 'ORDER_EXPIRED';
  }
}

/** Legacy history marked an unknown outcome as failed. It is still unresolved. */
export function isUnresolvedSwapStatus(status?: ChatTradeStatusPayload | null): boolean {
  return Boolean(status && status.status !== 'success' && (
    (status.status === 'pending' && !(!status.request_id && (status.stage === 'prepare' || status.stage === 'quote'))) ||
    status.error_code === 'EXECUTION_STATUS_UNKNOWN'
  ));
}

export function statusFromSwapIntent(
  previous: ChatTradeStatusPayload,
  intent: JupiterIntent,
): ChatTradeStatusPayload {
  if (!previous.request_id || intent.requestId !== previous.request_id) {
    throw new Error('返回的交易编号不匹配，请重新查询原交易');
  }
  const signature = intent.signature || previous.signature || null;
  const common = {
    ...previous,
    signature,
    started_at: intent.submittedAt || intent.createdAt || previous.started_at,
    explorer_url: signature ? `https://solscan.io/tx/${signature}` : null,
  };
  if (intent.state === 'confirmed' && signature) {
    return { ...common, status: 'success', stage: 'confirm', error_code: null, error: null };
  }
  if (intent.state === 'failed') {
    const onChain = intent.errorCode === 'chain_execution_failed';
    return {
      ...common, status: 'failed', stage: onChain ? 'confirm' : 'submit',
      error_code: onChain ? 'CHAIN_TRANSACTION_FAILED' : 'TRADE_FAILED',
      error: onChain ? '链上交易已失败，可核对后重新报价。' : '原交易记录标记为提交失败，请先核对钱包中的交易记录。',
    };
  }
  if (intent.state === 'expired') {
    const submitted = intent.errorCode === 'transaction_expired';
    return {
      ...common, status: 'failed', stage: submitted ? 'confirm' : 'prepare',
      error_code: submitted ? 'TRANSACTION_EXPIRED' : 'ORDER_EXPIRED',
      error: submitted ? '交易已过期，链上未找到成交记录，本次兑换未完成。可以重新获取报价。'
        : '原待签名交易已过期，服务端已禁止提交。可以重新报价。',
    };
  }
  if (intent.state === 'awaiting_signature') {
    return {
      ...common, status: 'pending', stage: 'prepare', error_code: null,
      error: '服务端尚未检测到提交。请核对原钱包弹窗；如已关闭，请等待原请求过期后再查询。',
    };
  }
  return {
    ...common, status: 'pending', stage: 'reconcile',
    error_code: 'EXECUTION_STATUS_UNKNOWN',
    error: '原交易结果尚待确认，请查询状态，勿重复提交。',
  };
}

type IntentResponse = { ok: boolean; intent?: JupiterIntent };

/** Only reads/reconciles one existing intent; never prepares or submits a swap. */
export async function recoverSwapTradeStatus(
  previous: ChatTradeStatusPayload,
  operations: {
    getIntent: (requestId: string) => Promise<IntentResponse>;
    reconcileIntent: (requestId: string) => Promise<IntentResponse>;
  },
): Promise<ChatTradeStatusPayload> {
  const requestId = previous.request_id;
  if (!requestId) throw new Error('缺少原交易编号，请先核对钱包交易记录');
  const response = await operations.getIntent(requestId);
  if (!response.ok || !response.intent) throw new Error('暂时无法读取原交易，请稍后再查');
  let intent = response.intent;
  // Check identity before asking the server to reconcile anything.
  statusFromSwapIntent(previous, intent);
  if (['submitting', 'executing', 'submitted', 'unknown'].includes(intent.state)) {
    const reconciled = await operations.reconcileIntent(requestId);
    if (!reconciled.ok || !reconciled.intent) throw new Error('暂时无法核对原交易，请稍后再查');
    intent = reconciled.intent;
  }
  return statusFromSwapIntent(previous, intent);
}

export function swapRecoveryStorageKey(ownerId: string | undefined, draftKey: string): string {
  return `noa.swap-recovery.v1:${ownerId || 'anonymous'}:${draftKey}`;
}

export function loadSwapRecoveryStatus(storage: DraftStorage | null, key: string): ChatTradeStatusPayload | null {
  try {
    const status = JSON.parse(storage?.getItem(key) || 'null') as ChatTradeStatusPayload | null;
    return status && typeof status.request_id === 'string' && status.request_id.length <= 200 &&
      isUnresolvedSwapStatus(status) ? { ...status, status: 'pending', stage: 'reconcile' } : null;
  } catch { return null; }
}

export function persistSwapRecoveryStatus(
  storage: DraftStorage | null,
  key: string,
  status: ChatTradeStatusPayload,
): void {
  try {
    if (isUnresolvedSwapStatus(status) && status.request_id) {
      // Explicit fields prevent transaction bytes or provider errors entering storage.
      storage?.setItem(key, JSON.stringify({
        status: 'pending', stage: 'reconcile', action: 'swap',
        request_id: status.request_id, signature: status.signature || null,
        amount: status.amount, input_symbol: status.input_symbol, output_symbol: status.output_symbol,
        error_code: 'EXECUTION_STATUS_UNKNOWN',
      }));
    } else {
      const current = loadSwapRecoveryStatus(storage, key);
      // Identical trade terms can recur in one chat. An old receipt must not
      // delete the newer request's recovery record when history mounts.
      if (!current || current.request_id === status.request_id) storage?.removeItem(key);
    }
  } catch { /* Server history remains the fallback when storage is unavailable. */ }
}
