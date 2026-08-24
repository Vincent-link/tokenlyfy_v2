import { VersionedTransaction } from '@solana/web3.js';
import type { WalletContextState } from '@solana/wallet-adapter-react';
import { apiGet, apiPost } from './client';
import { getWalletAuthSession } from './wallet';
import { requestWalletSignature } from './walletSigningFlow';

export const SOL_MINT = 'So11111111111111111111111111111111111111112';
export const USDC_MINT = 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v';
export const USDT_MINT = 'Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB';
export const JUP_MINT = 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN';

export interface TokenInfo {
  mint: string;
  symbol: string;
  name: string;
  decimals: number;
  logo_uri?: string;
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
  execution?: {
    inputMint: string;
    outputMint: string;
    amount: string;
    slippageBps?: number | null;
  };
}

export interface JupiterOrderResponse {
  ok: boolean;
  error?: string;
  requestId?: string;
  transaction?: string;
  lastValidBlockHeight?: number;
  expireAt?: string;
  router?: string;
  mode?: string;
}

export interface JupiterExecuteResponse {
  ok: boolean;
  error?: string;
  status?: 'Success' | 'Failed';
  signature?: string;
  code?: number;
  totalInputAmount?: string;
  totalOutputAmount?: string;
}

export interface PreparedSwapOrder {
  requestId: string;
  transaction: string;
  walletAddress: string;
  preparedAtMs: number;
  expiresAtMs: number;
}

export function toAtomicAmount(human: string, decimals: number): string {
  const clean = human.trim();
  if (!clean) return '0';
  const [wholeRaw, fracRaw = ''] = clean.split('.');
  const whole = wholeRaw.replace(/[^\d]/g, '') || '0';
  const frac = fracRaw.replace(/[^\d]/g, '').padEnd(decimals, '0').slice(0, decimals);
  return `${whole}${frac}`.replace(/^0+/, '') || '0';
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
  });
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
  candidates?: DiscoveryCandidate[];
  error?: string;
}

export function searchTokens(q: string, limit = 20): Promise<TokenSearchResponse> {
  return apiGet<TokenSearchResponse>('/trading/solana/tokens/search', { q, limit });
}

export function discoverTokens(
  category: 'toporganicscore' | 'toptraded' | 'toptrending' = 'toporganicscore',
  interval: '5m' | '1h' | '6h' | '24h' = '1h',
  limit = 12,
): Promise<DiscoveryResponse> {
  return apiGet<DiscoveryResponse>('/trading/solana/discover', { category, interval, limit });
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

export function createJupiterOrder(execution: NonNullable<SwapPreviewResponse['execution']>): Promise<JupiterOrderResponse> {
  return apiPost<JupiterOrderResponse>('/trading/solana/swap/order', {
    inputMint: execution.inputMint,
    outputMint: execution.outputMint,
    amount: execution.amount,
    slippageBps: execution.slippageBps,
  });
}

export function executeJupiterOrder(
  requestId: string,
  signedTransaction: string,
): Promise<JupiterExecuteResponse> {
  return apiPost<JupiterExecuteResponse>('/trading/solana/swap/execute', {
    requestId,
    signedTransaction,
  });
}

/** Map raw wallet / API errors to short Chinese UI copy. */
export function friendlySwapError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err ?? '');
  const lower = raw.toLowerCase();

  if (raw === 'WALLET_SIGNATURE_TIMEOUT') {
    return '钱包在 30 秒内没有响应。请解锁钱包并检查浏览器工具栏中的钱包窗口，然后重新准备交易。';
  }
  if (/prepared swap order expired|订单已过期|order expired/i.test(raw)) {
    return '待签名交易已过期，请重新准备并核对最新报价。';
  }

  // 滑点 / 模拟失败优先于「用户取消」。
  if (
    /slippage tolerance has been exceeded|slippage.?exceed|0x1771|custom program error:\s*0x1771/i.test(
      raw,
    ) ||
    lower.includes('slippage')
  ) {
    return '报价已过期或价格波动超过滑点。请点「刷新报价」后立即 Confirm。';
  }
  if (
    /unable to simulate|simulation failed|failed to simulate|无法模拟|simulate.*result/i.test(raw)
  ) {
    return '钱包无法模拟该交易（报价可能已过期）。请点「刷新报价」后立即 Confirm。';
  }
  if (
    /user rejected|rejected the request|denied|取消|拒绝|user cancelled/i.test(raw) ||
    lower.includes('4001') ||
    lower.includes('user_rejected')
  ) {
    return '你已在钱包中取消签名。若刚才出现滑点/模拟失败，请刷新报价后再试。';
  }
  if (/insufficient|not enough|余额不足|funds|lamports/i.test(raw)) {
    return '余额不足，请减少兑换数量或预留约 0.01 SOL 作为网络费。';
  }
  if (/wallet.*locked|locked wallet|wallet is locked|钱包.*锁定/i.test(raw)) {
    return '钱包当前处于锁定状态，请先解锁 Phantom 或 Backpack 后重试。';
  }
  if (/phantom|backpack|wallet not found|请连接.*钱包|signtransaction|no provider/i.test(raw)) {
    return '未检测到可用的 Solana 钱包，请安装并解锁 Phantom 或 Backpack 后重试。';
  }
  return raw || '交易失败，请稍后重试';
}

function requireSigningWallet(wallet: WalletContextState): string {
  if (!wallet.publicKey || !wallet.connected) throw new Error('请先连接 Solana 钱包');
  if (!wallet.signTransaction) throw new Error('当前钱包不支持交易签名');
  return wallet.publicKey.toBase58();
}

export async function prepareSignedSwap(
  preview: SwapPreviewResponse,
  wallet: WalletContextState,
): Promise<PreparedSwapOrder> {
  if (!preview.execution) throw new Error('缺少结构化交易参数，请先刷新报价');
  const walletAddress = requireSigningWallet(wallet);
  const session = await getWalletAuthSession();
  if (!session.ok || !session.address) throw new Error('登录已过期，请重新签名登录');
  if (session.address !== walletAddress) {
    throw new Error('当前钱包账户与登录账户不一致，请重新登录');
  }

  const order = await createJupiterOrder(preview.execution);
  if (!order.ok || !order.transaction || !order.requestId) {
    throw new Error(order.error || 'Jupiter 无法创建可签名交易');
  }

  const preparedAtMs = Date.now();
  const serverExpiryMs = order.expireAt ? Date.parse(order.expireAt) : Number.NaN;
  const fallbackExpiryMs = preparedAtMs + 45_000;
  return {
    requestId: order.requestId,
    transaction: order.transaction,
    walletAddress,
    preparedAtMs,
    expiresAtMs: Number.isFinite(serverExpiryMs)
      ? Math.min(serverExpiryMs, fallbackExpiryMs)
      : fallbackExpiryMs,
  };
}

export async function signAndExecutePreparedSwap(
  prepared: PreparedSwapOrder,
  wallet: WalletContextState,
): Promise<string> {
  const walletAddress = requireSigningWallet(wallet);
  if (walletAddress !== prepared.walletAddress) {
    throw new Error('当前钱包账户与准备交易时不一致，请重新准备交易');
  }
  if (Date.now() >= prepared.expiresAtMs - 1_500) {
    throw new Error('Prepared swap order expired');
  }

  const tx = VersionedTransaction.deserialize(base64ToUint8Array(prepared.transaction));
  // requestWalletSignature invokes signTransaction before the first await,
  // preserving this button click's transient user activation.
  const signed = await requestWalletSignature(() => wallet.signTransaction!(tx));
  const signedTx = toVersionedTransaction(signed);
  const serialized = uint8ArrayToBase64(signedTx.serialize());

  const result = await executeJupiterOrder(prepared.requestId, serialized);
  if (!result.ok || result.status !== 'Success' || !result.signature) {
    throw new Error(result.error || `交易执行失败（code ${result.code ?? 'unknown'}）`);
  }
  return result.signature;
}

export async function executeSignedSwap(
  preview: SwapPreviewResponse,
  wallet: WalletContextState,
): Promise<string> {
  const prepared = await prepareSignedSwap(preview, wallet);
  return signAndExecutePreparedSwap(prepared, wallet);
}
