import { VersionedTransaction } from '@solana/web3.js';
import type { WalletContextState } from '@solana/wallet-adapter-react';
import { ApiError, apiGet, apiPost } from './client';
import { getWalletAuthSession } from './wallet';
import { requestWalletSignature } from './walletSigningFlow';
import { toAtomicAmount } from '../lib/swapAmount';
import {
  friendlySwapApiError,
  friendlySwapRawProviderError,
} from '../lib/swapErrorPolicy';
import { swapSubmissionBlockCode, type SwapSubmissionStatus } from '../lib/swapSubmissionPolicy';
import { SwapExecutionFailedError, SwapExecutionPendingError, SwapOrderExpiredError } from '../lib/swapRecovery';
export { toAtomicAmount } from '../lib/swapAmount';

export const SOL_MINT = 'So11111111111111111111111111111111111111112';
export const USDC_MINT = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';
export const USDT_MINT = 'Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB';
export const JUP_MINT = 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN';

export interface SwapCosts {
  networkFeeLamports: number;
  accountRentLamports?: number;
  refundableRentLamports?: number;
  existingWrappedSolLamports?: number;
  requiredSolLamports?: number;
}

export interface TokenInfo {
  mint: string;
  symbol: string;
  name: string;
  decimals: number;
  logo_uri?: string;
  token_program?: string;
  tags?: string[];
  verified?: boolean;
  liquidity_usd?: number;
  holder_count?: number;
  organic_score?: number;
  market_cap_usd?: number | null;
  price_usd?: number | null;
  first_pool_at?: string | null;
  mint_authority_disabled?: boolean | null;
  freeze_authority_disabled?: boolean | null;
  top_holders_percentage?: number | null;
  stats_24h?: Record<string, unknown>;
  risk?: TokenRisk;
}

export interface TokenRisk {
  score: number;
  level: 'low' | 'medium' | 'high' | 'critical';
  eligible_for_discovery: boolean;
  eligible_for_swap: boolean;
  reasons: string[];
  warnings: string[];
  metrics?: Record<string, unknown>;
}

export const SOL_TOKEN: TokenInfo = {
  mint: SOL_MINT,
  symbol: 'SOL',
  name: 'Solana',
  decimals: 9,
};

export const USDC_TOKEN: TokenInfo = {
  mint: USDC_MINT,
  symbol: 'USDC',
  name: 'USD Coin',
  decimals: 6,
};

export const USDT_TOKEN: TokenInfo = {
  mint: USDT_MINT,
  symbol: 'USDT',
  name: 'Tether USD',
  decimals: 6,
};

export const JUP_TOKEN: TokenInfo = {
  mint: JUP_MINT,
  symbol: 'JUP',
  name: 'Jupiter',
  decimals: 6,
};

/** 聊天 / URL 符号引导用的已知代币（任意 SPL 仍走搜索） */
export const KNOWN_TOKENS_BY_SYMBOL: Record<string, TokenInfo> = {
  SOL: SOL_TOKEN,
  USDC: USDC_TOKEN,
  USDT: USDT_TOKEN,
  JUP: JUP_TOKEN,
};

export const KNOWN_TOKENS_BY_MINT: Record<string, TokenInfo> = {
  [SOL_MINT]: SOL_TOKEN,
  [USDC_MINT]: USDC_TOKEN,
  [USDT_MINT]: USDT_TOKEN,
  [JUP_MINT]: JUP_TOKEN,
};

/** Solana 当前支持的兑换方向（兼容旧 SOL↔USDC 路径） */
export type SwapDirection = 'SOL_USDC' | 'USDC_SOL';

export function swapDirectionFromSymbols(
  inputSymbol?: string | null,
  outputSymbol?: string | null,
): SwapDirection {
  const inp = (inputSymbol || 'SOL').toUpperCase();
  const out = (outputSymbol || 'USDC').toUpperCase();
  if (inp === 'USDC' && out === 'SOL') return 'USDC_SOL';
  return 'SOL_USDC';
}

export function symbolsForDirection(direction: SwapDirection): { input: string; output: string } {
  return direction === 'USDC_SOL'
    ? { input: 'USDC', output: 'SOL' }
    : { input: 'SOL', output: 'USDC' };
}

export function tokensForDirection(direction: SwapDirection): { input: TokenInfo; output: TokenInfo } {
  return direction === 'USDC_SOL'
    ? { input: USDC_TOKEN, output: SOL_TOKEN }
    : { input: SOL_TOKEN, output: USDC_TOKEN };
}

export interface SwapPreviewResponse {
  ok: boolean;
  error?: string;
  input?: {
    symbol: string;
    amount: string;
    mint: string;
  };
  output?: {
    symbol: string;
    amount: string;
    mint: string;
  };
  minimumReceived?: string;
  priceImpactPct?: string;
  estimatedTimeSeconds?: number;
  networkFeeUsd?: string;
  feeBps?: number;
  feePercent?: number;
  platformFeeBps?: number;
  platformFeePercent?: number;
  tokenlyfyFeeConfigured?: boolean;
  tokenlyfyFeeApplied?: boolean;
  tokenlyfyFeeBps?: number;
  tokenlyfyFeePercent?: number;
  feeMint?: string;
  quote?: Record<string, unknown>;
  router?: string;
  mode?: string;
  risk?: TokenRisk;
  inputBalance?: {
    asset: string;
    available: string;
    availableAtomic: string;
  } | null;
  submission?: SwapSubmissionStatus;
  costs?: SwapCosts;
  validation?: SwapCosts & {
    version: string;
    summaryHash: string;
    messageHash: string;
    wallet: string;
    inputMint: string;
    outputMint: string;
    inputAmount: string;
    minimumOutputAmount: string;
    networkFeeLamports: number;
    simulationSlot: number;
    expiresAt: number;
  };
  execution?: {
    inputMint: string;
    outputMint: string;
    amount: string;
    slippageBps?: number | null;
  };
}

export interface JupiterOrderResponse extends SwapPreviewResponse {
  requestId?: string;
  transaction?: string;
  lastValidBlockHeight?: number;
  expireAt?: string;
  router?: string;
  mode?: string;
  readiness?: {
    transactionReady: boolean;
    gasless?: boolean;
    signatureFeeLamports?: number | string | null;
    prioritizationFeeLamports?: number | string | null;
    rentFeeLamports?: number | string | null;
    feePayer?: string | null;
    rentPayer?: string | null;
  };
}

export interface JupiterExecuteResponse {
  ok: boolean;
  error?: string;
  status?: 'Success' | 'Failed';
  signature?: string;
  code?: number;
  totalInputAmount?: string;
  totalOutputAmount?: string;
  intent?: JupiterIntent;
}

export type JupiterIntentState =
  | 'awaiting_signature'
  | 'submitting'
  | 'executing'
  | 'submitted'
  | 'confirmed'
  | 'failed'
  | 'expired'
  | 'unknown';

export interface JupiterIntent {
  requestId: string;
  state: JupiterIntentState;
  inputMint?: string;
  outputMint?: string;
  amount?: string;
  signature?: string | null;
  status?: string | null;
  errorCode?: string | null;
  error?: string | null;
  createdAt?: string;
  expiresAt?: string;
  submittedAt?: string | null;
  confirmedAt?: string | null;
  lastCheckedAt?: string | null;
  attemptCount?: number;
  version?: number;
}

export interface PreparedSwapOrder {
  requestId: string;
  transaction: string;
  walletAddress: string;
  preparedAtMs: number;
  expiresAtMs: number;
  /** Message bytes already checked against the server's independent review. */
  verifiedMessage: string;
  /** 与 transaction 来自同一次 Jupiter Order 的审核条款。 */
  review: SwapPreviewResponse;
}

export function solAddressFromUserId(userId?: string | null): string {
  if (!userId?.startsWith('addr_sol_')) return '';
  return userId.slice('addr_sol_'.length);
}

function base64ToUint8Array(base64: string): Uint8Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function uint8ArrayToBase64(bytes: Uint8Array): string {
  let binary = '';
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary);
}

/**
 * Phantom / wallet-adapter 可能返回另一份 @solana/web3.js 打出来的 VersionedTransaction，
 * `instanceof` 会失败；若回退到未签名原 tx，后续 /trading/solana/send 会 502。
 */
function toVersionedTransaction(tx: unknown): VersionedTransaction {
  if (tx instanceof VersionedTransaction) return tx;
  if (
    tx &&
    typeof tx === 'object' &&
    typeof (tx as { serialize?: unknown }).serialize === 'function'
  ) {
    const bytes = (tx as { serialize: () => Uint8Array }).serialize();
    return VersionedTransaction.deserialize(bytes);
  }
  throw new Error('钱包返回的签名交易无效');
}

/** 对话内兑换默认滑点：100 bps = 1%（Jupiter / Phantom 常用下限） */
export const DEFAULT_SWAP_SLIPPAGE_BPS = 100;

/** 报价在 UI 上视为过期的时长；Confirm 前仍会强制再拉一次 quote */
export const SWAP_QUOTE_TTL_MS = 20_000;

/** 浏览器报价请求的硬超时；必须大于服务端默认的 8 秒总预算。 */
export const SWAP_QUOTE_REQUEST_TIMEOUT_MS = 12_000;

/** 创建 Jupiter 待签名交易的浏览器硬超时。 */
export const SWAP_PREPARE_REQUEST_TIMEOUT_MS = 15_000;

export type SwapRequestOperation = 'quote' | 'prepare';
export type SwapRequestFailureCode = 'ABORTED' | 'TIMEOUT';

/** Stable request classification used by the card instead of parsing DOMException text. */
export class SwapRequestError extends Error {
  readonly code: SwapRequestFailureCode;
  readonly operation: SwapRequestOperation;

  constructor(operation: SwapRequestOperation, code: SwapRequestFailureCode) {
    super(`SWAP_${operation.toUpperCase()}_${code}`);
    this.name = 'SwapRequestError';
    this.code = code;
    this.operation = operation;
  }
}

export function previewSwap(
  amount: string,
  direction: SwapDirection = 'SOL_USDC',
  slippageBps = DEFAULT_SWAP_SLIPPAGE_BPS,
): Promise<SwapPreviewResponse> {
  const pair = tokensForDirection(direction);
  return previewSwapByTokens(amount, pair.input, pair.output, slippageBps);
}

export function previewSwapByTokens(
  amount: string,
  input: TokenInfo,
  output: TokenInfo,
  slippageBps = DEFAULT_SWAP_SLIPPAGE_BPS,
  options?: { signal?: AbortSignal },
): Promise<SwapPreviewResponse> {
  return apiPost<SwapPreviewResponse>('/trading/solana/swap/preview', {
    inputMint: input.mint,
    outputMint: output.mint,
    amount: toAtomicAmount(amount, input.decimals),
    inputSymbol: input.symbol,
    outputSymbol: output.symbol,
    inputDecimals: input.decimals,
    outputDecimals: output.decimals,
    slippageBps,
  }, undefined, options);
}

export function previewSolToUsdc(
  amountSol: string,
  slippageBps = DEFAULT_SWAP_SLIPPAGE_BPS,
): Promise<SwapPreviewResponse> {
  return previewSwap(amountSol, 'SOL_USDC', slippageBps);
}

export function previewUsdcToSol(
  amountUsdc: string,
  slippageBps = DEFAULT_SWAP_SLIPPAGE_BPS,
): Promise<SwapPreviewResponse> {
  return previewSwap(amountUsdc, 'USDC_SOL', slippageBps);
}

export interface TokenSearchResponse {
  ok: boolean;
  query?: string;
  tokens?: TokenInfo[];
  error?: string;
}

export interface DiscoveryCandidate {
  token: TokenInfo & {
    price_usd?: number | null;
    market_cap_usd?: number | null;
    liquidity_usd?: number | null;
    holder_count?: number | null;
    organic_score?: number | null;
  };
  risk: TokenRisk;
  rationale: string[];
}

export interface DiscoveryResponse {
  ok: boolean;
  category?: string;
  interval?: string;
  disclaimer?: string;
  stale?: boolean;
  cached?: boolean;
  cached_at?: string | null;
  candidates?: DiscoveryCandidate[];
  error?: string;
}

export function searchTokens(
  q: string,
  limit = 20,
  options?: { signal?: AbortSignal },
): Promise<TokenSearchResponse> {
  return apiGet<TokenSearchResponse>('/trading/solana/tokens/search', { q, limit }, undefined, options);
}

export function discoverTokens(
  category: 'toporganicscore' | 'toptraded' | 'toptrending' = 'toporganicscore',
  interval: '5m' | '1h' | '6h' | '24h' = '1h',
  limit = 12,
  options?: { signal?: AbortSignal },
): Promise<DiscoveryResponse> {
  return apiGet<DiscoveryResponse>(
    '/trading/solana/discover',
    { category, interval, limit },
    undefined,
    options,
  );
}

export function getTokenByMint(mint: string): Promise<{ ok: boolean; token?: TokenInfo; error?: string }> {
  return apiGet<{
    ok: boolean;
    token?: TokenInfo;
    risk?: TokenRisk;
    error?: string;
  }>(`/trading/solana/tokens/${encodeURIComponent(mint)}/risk`).then((res) => ({
    ...res,
    token: res.token ? { ...res.token, risk: res.risk } : undefined,
  }));
}

export function createJupiterOrder(
  execution: NonNullable<SwapPreviewResponse['execution']>,
  options?: { signal?: AbortSignal },
): Promise<JupiterOrderResponse> {
  return apiPost<JupiterOrderResponse>('/trading/solana/swap/prepare', {
    inputMint: execution.inputMint,
    outputMint: execution.outputMint,
    amount: execution.amount,
    slippageBps: execution.slippageBps,
  }, undefined, options);
}

export function executeJupiterOrder(
  requestId: string,
  signedTransaction: string,
  options?: { signal?: AbortSignal },
): Promise<JupiterExecuteResponse> {
  return apiPost<JupiterExecuteResponse>('/trading/solana/swap/execute', {
    requestId,
    signedTransaction,
  }, undefined, options);
}

export function getJupiterIntent(
  requestId: string,
  options?: { signal?: AbortSignal },
): Promise<{ ok: boolean; intent?: JupiterIntent; error?: string }> {
  return apiGet<{ ok: boolean; intent?: JupiterIntent; error?: string }>(
    `/trading/solana/swap/intents/${encodeURIComponent(requestId)}`,
    undefined,
    undefined,
    options,
  );
}

export function reconcileJupiterIntent(
  requestId: string,
  options?: { signal?: AbortSignal },
): Promise<{ ok: boolean; intent?: JupiterIntent; error?: string }> {
  return apiPost<{ ok: boolean; intent?: JupiterIntent; error?: string }>(
    `/trading/solana/swap/intents/${encodeURIComponent(requestId)}/reconcile`,
    {},
    undefined,
    options,
  );
}

async function recoverJupiterIntent(requestId: string): Promise<string | null> {
  // The execute response can be lost after Jupiter accepted the signed
  // transaction. Poll durable server state instead of submitting it again.
  const controller = new AbortController();
  const deadline = globalThis.setTimeout(() => controller.abort(), 15_000);
  try {
    for (let attempt = 0; attempt < 6 && !controller.signal.aborted; attempt += 1) {
      try {
        const current = await getJupiterIntent(requestId, { signal: controller.signal });
        let intent = current.intent;
        if (
          intent?.signature &&
          ['submitting', 'executing', 'submitted', 'unknown'].includes(intent.state)
        ) {
          intent = (await reconcileJupiterIntent(requestId, { signal: controller.signal })).intent || intent;
        }
        if (intent?.state === 'confirmed' && intent.signature) return intent.signature;
        if (intent?.state === 'failed') {
          throw new SwapExecutionFailedError();
        }
        if (intent?.state === 'expired') throw new SwapOrderExpiredError(intent.errorCode === 'transaction_expired');
      } catch (error) {
        if (error instanceof SwapExecutionFailedError || error instanceof SwapOrderExpiredError) throw error;
      }
      if (attempt < 5 && !controller.signal.aborted) {
        await new Promise((resolve) => globalThis.setTimeout(resolve, 1_500));
      }
    }
    return null;
  } finally {
    globalThis.clearTimeout(deadline);
  }
}

function activeUiLocale(): 'zh' | 'en' {
  return typeof document !== 'undefined' &&
    document.documentElement?.lang?.toLowerCase().startsWith('en')
    ? 'en'
    : 'zh';
}

/** Map raw wallet / API errors to short localized UI copy. */
export function friendlySwapError(
  err: unknown,
  locale: 'zh' | 'en' = activeUiLocale(),
): string {
  const isEn = locale === 'en';
  if (err instanceof SwapOrderExpiredError && err.code === 'TRANSACTION_EXPIRED') return err.message;
  const raw = err instanceof Error ? err.message : String(err ?? '');
  const lower = raw.toLowerCase();

  if (err instanceof ApiError) {
    const mapped = friendlySwapApiError(err.code, raw, err.details);
    if (mapped) return mapped;
  }

  const providerFallback = friendlySwapRawProviderError(raw);
  if (providerFallback) return providerFallback;

  if (raw === 'WALLET_SIGNATURE_TIMEOUT') {
    return isEn
      ? 'Wallet did not respond within 30 seconds. Unlock your wallet, check the extension window, and prepare the trade again.'
      : '钱包在 30 秒内没有响应。请解锁钱包并检查浏览器工具栏中的钱包窗口，然后重新准备交易。';
  }
  if (raw === 'SWAP_QUOTE_TIMEOUT') {
    return isEn
      ? 'Quote request timed out. Check your network and fetch a new quote.'
      : '报价服务响应超时，已停止等待。请检查网络后重新获取报价。';
  }
  if (err instanceof SwapRequestError) {
    if (err.operation === 'prepare' && err.code === 'TIMEOUT') {
      return isEn
        ? 'Preparing the transaction timed out. Check your network and try preparing again.'
        : '准备交易超时，已结束等待。请检查网络并重新准备交易。';
    }
    if (err.operation === 'prepare' && err.code === 'ABORTED') {
      return isEn
        ? 'Stopped preparing the transaction. Review the quote and retry when ready.'
        : '已停止准备交易。你可以核对报价后重新尝试。';
    }
    if (err.code === 'TIMEOUT') {
      return isEn
        ? 'Quote request timed out. Check your network and fetch a new quote.'
        : '报价服务响应超时，已停止等待。请检查网络后重新获取报价。';
    }
    return isEn
      ? 'Stopped waiting for the quote. Check your network and request a new quote.'
      : '已停止等待报价。你可以检查网络后重新获取。';
  }
  if (/prepared swap order expired|订单已过期|order expired/i.test(raw)) {
    return isEn
      ? 'The prepared transaction expired. Prepare again and verify the latest quote.'
      : '待签名交易已过期，请重新准备并核对最新报价。';
  }
  if (/交易状态待确认|结果暂时未知|transaction status unknown/i.test(raw)) {
    return isEn
      ? 'Wallet signature completed, but on-chain confirmation is still pending. Do not resubmit; refresh status shortly.'
      : '钱包已完成签名，但链上结果暂时无法确认。请勿重复提交，可稍后刷新交易状态。';
  }

  // 滑点 / 模拟失败优先于「用户取消」。
  if (
    /slippage tolerance has been exceeded|slippage.?exceed|0x1771|custom program error:\s*0x1771/i.test(
      raw,
    ) ||
    lower.includes('slippage')
  ) {
    return isEn
      ? 'Quote expired or price moved beyond slippage. Click Refresh Quote and Confirm promptly.'
      : '报价已过期或价格波动超过滑点。请点「刷新报价」后立即 Confirm。';
  }
  if (
    /unable to simulate|simulation failed|failed to simulate|无法模拟|simulate.*result/i.test(raw)
  ) {
    return isEn
      ? 'Wallet could not simulate this transaction (the quote may have expired). Refresh Quote and Confirm promptly.'
      : '钱包无法模拟该交易（报价可能已过期）。请点「刷新报价」后立即 Confirm。';
  }
  if (
    /user rejected|rejected the request|denied|取消|拒绝|user cancelled/i.test(raw) ||
    lower.includes('4001') ||
    lower.includes('user_rejected')
  ) {
    return isEn
      ? 'Signature was cancelled in your wallet. If simulation or slippage failed, refresh the quote and retry.'
      : '你已在钱包中取消签名。若刚才出现滑点/模拟失败，请刷新报价后再试。';
  }
  if (/insufficient.*(?:gas|fee|lamports)|(?:gas|fee).*insufficient/i.test(raw)) {
    return isEn
      ? 'Insufficient SOL for network fees. Deposit SOL and recheck balances.'
      : 'SOL 不足以支付本次网络费，请充值 SOL 后重新检测余额。';
  }
  if (/insufficient|not enough|余额不足|funds/i.test(raw)) {
    return isEn
      ? 'Insufficient input token balance. Reduce the amount or top up the asset, and keep a small amount of SOL for fees.'
      : '输入资产余额不足，请降低数量或充值该资产；网络费需另备少量 SOL，以钱包确认页为准。';
  }
  if (/wallet.*locked|locked wallet|wallet is locked|钱包.*锁定/i.test(raw)) {
    return isEn
      ? 'Your wallet is locked. Unlock Phantom or Backpack and try again.'
      : '钱包当前处于锁定状态，请先解锁 Phantom 或 Backpack 后重试。';
  }
  if (/phantom|backpack|wallet not found|请连接.*钱包|signtransaction|no provider/i.test(raw)) {
    return isEn
      ? 'No active Solana wallet detected. Install and unlock Phantom or Backpack, then retry.'
      : '未检测到可用的 Solana 钱包，请安装并解锁 Phantom 或 Backpack 后重试。';
  }
  if (isEn) {
    return 'Unable to complete the swap right now. Check your wallet and network, refresh the quote, and retry.';
  }
  return '交易暂时无法完成。请检查钱包与网络状态，刷新报价后重试。';
}

function requireSigningWallet(wallet: WalletContextState): string {
  if (!wallet.publicKey || !wallet.connected) throw new Error('请先连接 Solana 钱包');
  if (!wallet.signTransaction) throw new Error('当前钱包不支持交易签名');
  return wallet.publicKey.toBase58();
}

function assertSubmissionAvailable(review: SwapPreviewResponse): void {
  const code = swapSubmissionBlockCode(review.submission);
  if (code) throw new ApiError(503, {
    code,
    error: friendlySwapApiError(code, '', review.submission?.details) || undefined,
    details: review.submission?.details,
  });
}

function assertValidatedReview(review: SwapPreviewResponse, wallet: string): void {
  const proof = review.validation;
  const request = review.execution;
  const extendedCostsValid = proof?.version !== 'metis-accounts-v2' ||
    [proof.accountRentLamports, proof.refundableRentLamports, proof.existingWrappedSolLamports, proof.requiredSolLamports]
      .every((amount) => Number.isSafeInteger(amount) && amount! >= 0);
  if (!proof || !['metis-spl-v1', 'metis-accounts-v2'].includes(proof.version) || !request || !extendedCostsValid ||
      proof.wallet !== wallet || proof.inputMint !== request.inputMint ||
      proof.outputMint !== request.outputMint || proof.inputAmount !== request.amount ||
      !/^[a-f0-9]{64}$/.test(proof.messageHash) || !/^[a-f0-9]{64}$/.test(proof.summaryHash) ||
      !Number.isSafeInteger(proof.networkFeeLamports) || proof.networkFeeLamports <= 0 ||
      proof.networkFeeLamports > 100_000 || !Number.isSafeInteger(proof.simulationSlot) ||
      !Number.isFinite(proof.expiresAt) || Date.now() >= proof.expiresAt * 1000 - 1500) {
    throw new ApiError(400, { code: 'TRANSACTION_POLICY_REJECTED' });
  }
}

export async function prepareSignedSwap(
  preview: SwapPreviewResponse,
  wallet: WalletContextState,
  options?: {
    signal?: AbortSignal;
    /** `null` means the caller owns the single deadline timer. */
    timeoutMs?: number | null;
  },
): Promise<PreparedSwapOrder> {
  assertSubmissionAvailable(preview);
  if (!preview.execution) throw new Error('缺少结构化交易参数，请先刷新报价');
  const walletAddress = requireSigningWallet(wallet);
  const controller = new AbortController();
  let failureCode: SwapRequestFailureCode | null = null;
  const onExternalAbort = () => {
    if (controller.signal.aborted) return;
    failureCode = 'ABORTED';
    controller.abort('ABORTED');
  };
  if (options?.signal?.aborted) onExternalAbort();
  else options?.signal?.addEventListener('abort', onExternalAbort, { once: true });

  const timeoutMs = options?.timeoutMs === undefined
    ? SWAP_PREPARE_REQUEST_TIMEOUT_MS
    : options.timeoutMs;
  const timeout = timeoutMs == null
    ? null
    : globalThis.setTimeout(() => {
      if (controller.signal.aborted) return;
      failureCode = 'TIMEOUT';
      controller.abort('TIMEOUT');
    }, Math.max(1, timeoutMs));

  const awaitAbortable = <T>(factory: () => Promise<T>): Promise<T> => {
    if (controller.signal.aborted) {
      return Promise.reject(new SwapRequestError('prepare', failureCode || 'ABORTED'));
    }
    return new Promise<T>((resolve, reject) => {
      const onAbort = () => reject(new SwapRequestError('prepare', failureCode || 'ABORTED'));
      controller.signal.addEventListener('abort', onAbort, { once: true });
      try {
        factory().then(resolve, reject).finally(() => {
          controller.signal.removeEventListener('abort', onAbort);
        });
      } catch (error) {
        controller.signal.removeEventListener('abort', onAbort);
        reject(error);
      }
    });
  };

  try {
    const session = await awaitAbortable(() => getWalletAuthSession());
    if (!session.ok || !session.address) throw new Error('登录已过期，请重新签名登录');
    if (session.address !== walletAddress) {
      throw new Error('当前钱包账户与登录账户不一致，请重新登录');
    }

    const order = await awaitAbortable(() => createJupiterOrder(preview.execution!, {
      signal: controller.signal,
    }));
    if (!order.ok || !order.transaction || !order.requestId) {
      throw new Error(order.error || 'Jupiter 无法创建可签名交易');
    }
    // The service may have paused submission since the earlier quote.
    assertSubmissionAvailable(order);
    assertValidatedReview(order, walletAddress);
    const message = VersionedTransaction.deserialize(base64ToUint8Array(order.transaction)).message.serialize();
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', new Uint8Array(message)));
    const hex = Array.from(hash, (byte) => byte.toString(16).padStart(2, '0')).join('');
    if (hex !== order.validation!.messageHash) {
      throw new ApiError(400, { code: 'TRANSACTION_POLICY_REJECTED' });
    }

    const preparedAtMs = Date.now();
    const serverExpiryMs = order.expireAt ? Date.parse(order.expireAt) : Number.NaN;
    const fallbackExpiryMs = preparedAtMs + 45_000;
    return {
      requestId: order.requestId,
      transaction: order.transaction,
      walletAddress,
      verifiedMessage: uint8ArrayToBase64(message),
      preparedAtMs,
      expiresAtMs: Math.min(order.validation!.expiresAt * 1000, Number.isFinite(serverExpiryMs)
        ? Math.min(serverExpiryMs, fallbackExpiryMs)
        : fallbackExpiryMs),
      review: order,
    };
  } catch (error) {
    if (failureCode || controller.signal.aborted) {
      throw new SwapRequestError('prepare', failureCode || 'ABORTED');
    }
    throw error;
  } finally {
    if (timeout != null) globalThis.clearTimeout(timeout);
    options?.signal?.removeEventListener('abort', onExternalAbort);
  }
}

const NON_AMBIGUOUS_PRE_SUBMIT_CODES = new Set([
  'SUBMIT_DISABLED',
  'TRADING_DISABLED',
  'SEMANTIC_VALIDATION_UNAVAILABLE',
  'WALLET_TRADING_HALTED',
  'WALLET_HALTED',
]);

function isDeterministicPreSubmitError(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if (typeof error.status === 'number' && error.status >= 400 && error.status < 500) {
    return error.status !== 408 && error.status !== 429;
  }
  return Boolean(error.code && NON_AMBIGUOUS_PRE_SUBMIT_CODES.has(error.code));
}

export async function signAndExecutePreparedSwap(
  prepared: PreparedSwapOrder,
  wallet: WalletContextState,
  options?: { isCurrent?: () => boolean; onSigned?: () => void },
): Promise<string> {
  if (options?.isCurrent && !options.isCurrent()) throw new Error('交易草稿已取消或被替代');
  assertSubmissionAvailable(prepared.review);
  const walletAddress = requireSigningWallet(wallet);
  assertValidatedReview(prepared.review, walletAddress);
  if (walletAddress !== prepared.walletAddress) {
    throw new Error('当前钱包账户与准备交易时不一致，请重新准备交易');
  }
  if (Date.now() >= prepared.expiresAtMs - 1_500) {
    throw new Error('Prepared swap order expired');
  }

  const tx = VersionedTransaction.deserialize(base64ToUint8Array(prepared.transaction));
  if (!prepared.verifiedMessage || uint8ArrayToBase64(tx.message.serialize()) !== prepared.verifiedMessage) {
    throw new ApiError(400, { code: 'TRANSACTION_POLICY_REJECTED' });
  }
  // requestWalletSignature invokes signTransaction before the first await,
  // preserving this button click's transient user activation.
  const signed = await requestWalletSignature(() => wallet.signTransaction!(tx));
  // A wallet popup cannot be cancelled programmatically. Ignore its late signature
  // after the user cancels/replaces the draft or switches wallet/session.
  if (options?.isCurrent && !options.isCurrent()) throw new Error('交易草稿已取消或被替代');
  const signedTx = toVersionedTransaction(signed);
  const serialized = uint8ArrayToBase64(signedTx.serialize());
  options?.onSigned?.();

  const controller = new AbortController();
  const timeout = globalThis.setTimeout(() => controller.abort(), 20_000);
  let result: JupiterExecuteResponse;
  try {
    result = await executeJupiterOrder(prepared.requestId, serialized, {
      signal: controller.signal,
    });
  } catch (error) {
    if (isDeterministicPreSubmitError(error)) {
      throw error;
    }
    try {
      const recoveredSignature = await recoverJupiterIntent(prepared.requestId);
      if (recoveredSignature) return recoveredSignature;
    } catch (reconcileError) {
      if (reconcileError instanceof SwapExecutionFailedError || reconcileError instanceof SwapOrderExpiredError) {
        throw reconcileError;
      }
    }
    throw new SwapExecutionPendingError(prepared.requestId);
  } finally {
    globalThis.clearTimeout(timeout);
  }
  if (result.intent?.state === 'confirmed' && result.intent.signature) {
    return result.intent.signature;
  }
  if (result.intent?.state === 'expired') throw new SwapOrderExpiredError(result.intent.errorCode === 'transaction_expired');
  if (result.intent?.state === 'failed' || (!result.intent && result.status === 'Failed')) {
    throw new SwapExecutionFailedError();
  }
  // Jupiter Success 仅表示提交被接受；必须等 Solana RPC confirmed/finalized。
  if (result.signature || result.intent?.state === 'submitted' || result.intent?.state === 'unknown') {
    const recoveredSignature = await recoverJupiterIntent(prepared.requestId);
    if (recoveredSignature) return recoveredSignature;
  }
  throw new SwapExecutionPendingError(prepared.requestId, result.intent?.signature || result.signature);
}
