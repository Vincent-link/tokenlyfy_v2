import type { PortfolioTokenRow } from '../api/portfolio';
import { normalizeChatAssets, type ChatSelectedAsset } from './chatAssets.ts';

export const SOL_MINT = 'So11111111111111111111111111111111111111112';

export function isSolanaPortfolioChain(chainKey: string): boolean {
  return chainKey === 'solana' || chainKey.startsWith('solana:');
}

type SellToken = Pick<PortfolioTokenRow, 'kind' | 'symbol' | 'mint' | 'amount_human'>;

/** A sell entry selects an identified, held asset; it never selects an amount. */
export function portfolioSellAsset(chainKey: string, token: SellToken): ChatSelectedAsset | null {
  if (!isSolanaPortfolioChain(chainKey)) return null;
  const amount = Number(String(token.amount_human ?? '').replace(/,/g, ''));
  if (!Number.isFinite(amount) || amount <= 0) return null;
  const symbol = token.symbol?.trim().toUpperCase();
  if (!symbol || symbol === 'UNKNOWN' || !/^[A-Z0-9._!$-]{1,20}$/.test(symbol)) return null;
  if (token.kind === 'native' && (symbol !== 'SOL' || (token.mint && token.mint !== SOL_MINT))) return null;
  const mint = token.mint || (token.kind === 'native' ? SOL_MINT : '');
  if (symbol === 'SOL' && mint !== SOL_MINT) return null;
  return normalizeChatAssets([{ chain: 'solana', symbol, mint }])[0] ?? null;
}

export interface PortfolioSwapDraft {
  draftMessage: string;
  selected_assets: ChatSelectedAsset[];
}

/** Keep the existing SOL draft only when the snapshot supports its spendable amount. */
export function getPortfolioSwapDraft(byChainTokens: Record<string, PortfolioTokenRow[]>): PortfolioSwapDraft {
  for (const [chainKey, tokens] of Object.entries(byChainTokens)) {
    if (!isSolanaPortfolioChain(chainKey)) continue;
    const native = tokens.find(token => token.kind === 'native' && portfolioSellAsset(chainKey, token));
    if (!native) continue;
    const balance = Number(String(native.amount_human).replace(/,/g, ''));
    const spendable = balance - 0.01;
    const amount = Math.floor(Math.min(spendable * 0.25, 1) * 1e6) / 1e6;
    if (amount < 0.001) continue;
    return {
      draftMessage: `用 ${amount} SOL 换 USDC`,
      selected_assets: [portfolioSellAsset(chainKey, native)!],
    };
  }
  return {
    draftMessage: '我想兑换，请先帮我选择付款资产、数量和接收资产',
    selected_assets: [],
  };
}
