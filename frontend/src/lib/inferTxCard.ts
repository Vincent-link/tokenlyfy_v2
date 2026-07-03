import type { ChatTxCardPayload } from '../api/chat';
import { isDevnet } from './solanaCluster';

const WSOL_MINT = 'So11111111111111111111111111111111111111112';
const DEVNET_USDC_MINT = '4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU';

const SYMBOL_TO_MINT: Record<string, string> = {
  USDC: isDevnet() ? DEVNET_USDC_MINT : 'EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v',
  USDT: 'Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB',
  WSOL: WSOL_MINT,
  SOL: WSOL_MINT,
  JUP: isDevnet() ? WSOL_MINT : 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN',
  BONK: 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263',
};

const TOKEN_DECIMALS: Record<string, number> = {
  [WSOL_MINT]: 9,
  EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v: 6,
  [DEVNET_USDC_MINT]: 6,
  Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB: 6,
  JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN: 6,
};

const SWAP_PREVIEW_TRIG =
  /兑换预览|预览已生成|确认兑换|卖出.*买入|将\s*[\d.]+\s*\w+\s*(?:兑换|换为|换成|→|->)/is;
const SELL_RE = /卖出[：:\s]*([\d.]+)\s*([A-Za-z][A-Za-z0-9]*)/i;
const BUY_RE = /买入[：:\s]*([A-Za-z][A-Za-z0-9]*)/i;
const ARROW_SWAP_RE =
  /([\d.]+)\s*([A-Za-z][A-Za-z0-9]*)\s*(?:→|->|兑换为|换为|换成|兑换)\s*([A-Za-z][A-Za-z0-9]*)/i;

function parseSwapSymbols(content: string): [string, string, string] | null {
  const plain = content.replace(/\*+/g, '');
  const sell = SELL_RE.exec(plain);
  const buy = BUY_RE.exec(plain);
  if (sell && buy) {
    return [sell[1], sell[2].toUpperCase(), buy[1].toUpperCase()];
  }
  const arrow = ARROW_SWAP_RE.exec(plain);
  if (arrow) {
    return [arrow[1], arrow[2].toUpperCase(), arrow[3].toUpperCase()];
  }
  return null;
}

/** 历史消息无 tx_card 元数据时，从助手正文推断兑换卡片（与后端 infer 逻辑对齐）。 */
export function inferSwapTxCardFromContent(
  content: string,
  fromAddress?: string | null,
): ChatTxCardPayload | null {
  if (!content || !SWAP_PREVIEW_TRIG.test(content)) return null;
  const parsed = parseSwapSymbols(content);
  if (!parsed) return null;
  const [amount, inputSymbol, outputSymbol] = parsed;
  const inputMint = SYMBOL_TO_MINT[inputSymbol];
  const outputMint = SYMBOL_TO_MINT[outputSymbol];
  if (!inputMint || !outputMint) return null;
  return {
    type: 'swap',
    chain_id: 'solana',
    input_symbol: inputSymbol,
    output_symbol: outputSymbol,
    input_mint: inputMint,
    output_mint: outputMint,
    input_amount: amount,
    input_decimals: TOKEN_DECIMALS[inputMint] ?? 6,
    summary: `将 ${amount} ${inputSymbol} 兑换为 ${outputSymbol}`,
    from_address: fromAddress ?? null,
  };
}
