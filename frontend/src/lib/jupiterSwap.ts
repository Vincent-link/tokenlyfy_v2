import {
  Connection,
  SystemProgram,
  TransactionMessage,
  VersionedTransaction,
} from '@solana/web3.js';
import type { WalletContextState } from '@solana/wallet-adapter-react';
import { apiGet, apiPost } from '../api/client';
import { isDevnet } from './solanaCluster';

/** Devnet 测试：0.001 SOL 自转，验证签名与上链流程（非真实 Jupiter 兑换） */
const DEVNET_TEST_LAMPORTS = 1_000_000;

export interface SwapTxCardPayload {
  type: 'swap';
  chain_id: string;
  input_symbol: string;
  output_symbol: string;
  input_mint: string;
  output_mint: string;
  input_amount: string;
  input_decimals?: number;
  output_decimals?: number;
  summary?: string;
  from_address?: string | null;
}

const DEVNET_USDC_MINT = '4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU';

const OUTPUT_DECIMALS: Record<string, number> = {
  EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v: 6,
  [DEVNET_USDC_MINT]: 6,
  Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB: 6,
  JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN: 6,
  So11111111111111111111111111111111111111112: 9,
};

function toAtomicAmount(human: string, decimals: number): string {
  const parts = human.trim().split('.');
  const whole = parts[0]?.replace(/[^\d]/g, '') || '0';
  const frac = (parts[1] || '').replace(/[^\d]/g, '').padEnd(decimals, '0').slice(0, decimals);
  const combined = `${whole}${frac}`.replace(/^0+/, '') || '0';
  return combined;
}

function outputDecimals(card: SwapTxCardPayload): number {
  return card.output_decimals ?? OUTPUT_DECIMALS[card.output_mint] ?? 6;
}

interface JupiterQuoteResponse {
  ok: boolean;
  outAmount?: string;
  quote?: Record<string, unknown>;
  error?: string;
}

interface JupiterSwapResponse {
  ok: boolean;
  swapTransaction?: string;
  error?: string;
}

async function fetchDevnetMockQuote(
  card: SwapTxCardPayload,
): Promise<{ outAmount: string; outSymbol: string }> {
  const inDec = card.input_decimals ?? 6;
  const atomic = BigInt(toAtomicAmount(card.input_amount, inDec));
  const outDec = outputDecimals(card);
  const scale = BigInt(10) ** BigInt(Math.max(0, outDec - inDec + 1));
  const outAtomic = atomic * scale;
  return { outAmount: outAtomic.toString(), outSymbol: card.output_symbol };
}

export async function fetchSwapQuote(
  card: SwapTxCardPayload,
  slippageBps = 100,
): Promise<{ outAmount: string; outSymbol: string }> {
  if (isDevnet()) {
    return fetchDevnetMockQuote(card);
  }
  const decimals = card.input_decimals ?? 6;
  const amount = toAtomicAmount(card.input_amount, decimals);
  const data = await apiGet<JupiterQuoteResponse>('/trading/jupiter/quote', {
    inputMint: card.input_mint,
    outputMint: card.output_mint,
    amount,
    slippageBps,
  });
  if (!data.ok || !data.outAmount) {
    throw new Error(data.error || '获取报价失败');
  }
  return { outAmount: data.outAmount, outSymbol: card.output_symbol };
}

export function formatOutAmount(raw: string, decimals = 6): string {
  const n = Number(raw);
  if (!Number.isFinite(n)) return raw;
  const v = n / 10 ** decimals;
  if (v >= 1000) return v.toFixed(2);
  if (v >= 1) return v.toFixed(4);
  return v.toFixed(6);
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = '';
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]!);
  return btoa(binary);
}

function formatTxError(err: unknown, logs?: string[] | null): string {
  const raw = JSON.stringify(err);
  const logText = (logs || []).join('\n');
  if (/403|Access forbidden|forbidden/i.test(raw) || /403/i.test(logText)) {
    return 'Solana 节点拒绝访问（403）：请稍后重试，或联系管理员配置 RPC 节点';
  }
  if (/insufficient|Insufficient/i.test(raw) || /insufficient/i.test(logText)) {
    return '余额不足：请确认钱包里有足够的 JUP 和 SOL（手续费）';
  }
  if (/slippage|Slippage|0x1771/i.test(raw) || /slippage/i.test(logText)) {
    return '滑点超限：价格波动较大，请稍后重试或调高滑点';
  }
  if (/blockhash|expired|Blockhash/i.test(raw) || /blockhash/i.test(logText)) {
    return '交易已过期：请重新点击「确认兑换」获取最新报价后再签名';
  }
  return '链上执行失败：代币未兑换成功，仅扣除网络手续费。可点 Solscan 查看详情';
}

interface RpcSimulateResponse {
  ok: boolean;
  value?: { err?: unknown; logs?: string[] | null };
  error?: string;
}

interface RpcSendResponse {
  ok: boolean;
  signature?: string;
  error?: string;
}

interface RpcStatusResponse {
  ok: boolean;
  status?: {
    err?: unknown;
    confirmationStatus?: string;
    confirmations?: number | null;
  } | null;
  error?: string;
}

interface RpcBlockhashResponse {
  ok: boolean;
  blockhash?: string;
  error?: string;
}

async function broadcastSignedTransaction(txB64: string): Promise<string> {
  const sim = await apiPost<RpcSimulateResponse>('/trading/solana/simulate', {
    transaction: txB64,
  });
  if (!sim.ok) {
    throw new Error(sim.error || '模拟交易失败');
  }
  if (sim.value?.err) {
    throw new Error(formatTxError(sim.value.err, sim.value.logs));
  }

  let sig = '';
  try {
    const sent = await apiPost<RpcSendResponse>('/trading/solana/send', {
      transaction: txB64,
    });
    if (!sent.ok || !sent.signature) {
      throw new Error(sent.error || '广播交易失败');
    }
    sig = sent.signature;
    await confirmSignature(sig);
    return sig;
  } catch (e) {
    const msg = e instanceof Error ? e.message : '交易失败';
    const wrapped = new Error(msg) as Error & { txSig?: string };
    if (sig) wrapped.txSig = sig;
    throw wrapped;
  }
}

async function confirmSignature(signature: string, timeoutMs = 60_000): Promise<void> {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const res = await apiGet<RpcStatusResponse>('/trading/solana/signature-status', {
      signature,
    });
    if (!res.ok) {
      throw new Error(res.error || '查询交易状态失败');
    }
    const st = res.status;
    if (!st) {
      await new Promise((r) => setTimeout(r, 1500));
      continue;
    }
    if (st.err) {
      throw new Error(formatTxError(st.err));
    }
    const status =
      st.confirmationStatus ?? (st.confirmations === null ? 'confirmed' : undefined);
    if (status === 'confirmed' || status === 'finalized') {
      return;
    }
    await new Promise((r) => setTimeout(r, 1500));
  }
  throw new Error('确认超时：请在 Solscan 查看交易是否成功');
}

async function executeDevnetTestSwap(
  wallet: WalletContextState,
): Promise<string> {
  const pk = wallet.publicKey;
  if (!pk) throw new Error('请先连接 Phantom');
  if (!wallet.signTransaction) throw new Error('当前钱包不支持签名交易');

  const bh = await apiGet<RpcBlockhashResponse>('/trading/solana/blockhash');
  if (!bh.ok || !bh.blockhash) {
    throw new Error(bh.error || '获取 blockhash 失败');
  }

  const msg = new TransactionMessage({
    payerKey: pk,
    recentBlockhash: bh.blockhash,
    instructions: [
      SystemProgram.transfer({
        fromPubkey: pk,
        toPubkey: pk,
        lamports: DEVNET_TEST_LAMPORTS,
      }),
    ],
  }).compileToV0Message();

  const tx = new VersionedTransaction(msg);
  const signed = await wallet.signTransaction(tx);
  return broadcastSignedTransaction(bytesToBase64(signed.serialize()));
}

export function getExplorerTxUrl(signature: string): string {
  if (isDevnet()) {
    return `https://solscan.io/tx/${signature}?cluster=devnet`;
  }
  return `https://solscan.io/tx/${signature}`;
}

export async function executeJupiterSwap(
  _connection: Connection,
  wallet: WalletContextState,
  card: SwapTxCardPayload,
  slippageBps = 100,
): Promise<string> {
  const pk = wallet.publicKey;
  if (!pk) throw new Error('请先连接 Phantom');
  if (!wallet.signTransaction) throw new Error('当前钱包不支持签名交易');

  if (isDevnet()) {
    return executeDevnetTestSwap(wallet);
  }

  const decimals = card.input_decimals ?? 6;
  const amount = toAtomicAmount(card.input_amount, decimals);

  const quoteData = await apiGet<JupiterQuoteResponse>('/trading/jupiter/quote', {
    inputMint: card.input_mint,
    outputMint: card.output_mint,
    amount,
    slippageBps,
  });
  if (!quoteData.ok || !quoteData.quote) {
    throw new Error(quoteData.error || '获取报价失败');
  }

  const swapData = await apiPost<JupiterSwapResponse>('/trading/jupiter/swap', {
    quoteResponse: quoteData.quote,
    userPublicKey: pk.toBase58(),
  });
  if (!swapData.ok || !swapData.swapTransaction) {
    throw new Error(swapData.error || '构建交易失败');
  }

  const raw = atob(swapData.swapTransaction);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  const tx = VersionedTransaction.deserialize(bytes);
  const signed = await wallet.signTransaction(tx);
  return broadcastSignedTransaction(bytesToBase64(signed.serialize()));
}

export function getOutputDecimals(card: SwapTxCardPayload): number {
  return outputDecimals(card);
}
