export interface SwapSubmissionStatus {
  enabled: boolean;
  code?: string;
  details?: Record<string, unknown>;
}

const BLOCK_CODES = new Set([
  'TRADING_DISABLED',
  'SUBMIT_DISABLED',
  'SEMANTIC_VALIDATION_UNAVAILABLE',
  'TRANSACTION_ROUTE_UNSUPPORTED',
  'TRANSACTION_POLICY_REJECTED',
  'NETWORK_FEE_LIMIT_EXCEEDED',
  'TRANSACTION_SIMULATION_FAILED',
  'TRANSACTION_NOT_READY',
  'SUBMISSION_WALLET_REQUIRED',
]);

/** A quote or unsigned transaction alone does not mean submission is available. */
export function swapSubmissionBlockCode(status?: SwapSubmissionStatus | null): string | null {
  if (status?.enabled === true) return null;
  if (status?.code && BLOCK_CODES.has(status.code)) return status.code;
  return 'SUBMISSION_UNAVAILABLE';
}
