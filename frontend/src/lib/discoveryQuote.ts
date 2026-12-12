import { normalizeChatAssets, type ChatSelectedAsset } from './chatAssets.ts';

export interface DiscoveryQuoteAction {
  label: string;
  draftMessage: string;
  selected_assets: ChatSelectedAsset[];
}

/** Select the receiving asset without inventing a payment asset or amount. */
export function getDiscoveryQuoteAction(
  symbolRaw: string,
  mint: string,
): DiscoveryQuoteAction | null {
  const symbol = symbolRaw.trim().toUpperCase();
  const selected_assets = normalizeChatAssets([{ chain: 'solana', symbol, mint: mint.trim() }]);
  if (selected_assets.length === 0) return null;
  return {
    label: `预填买入 ${symbol}`,
    draftMessage: `我想买入 ${symbol}，请先让我选择付款资产和数量，再获取报价`,
    selected_assets,
  };
}
