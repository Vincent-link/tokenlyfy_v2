export interface ChatSelectedAsset {
  chain: 'solana';
  symbol: string;
  mint: string;
}

/** Validate transport data, not natural language. Never carry prices or amounts. */
export function normalizeChatAssets(value: unknown): ChatSelectedAsset[] {
  if (!Array.isArray(value) || value.length > 4) return [];
  const result: ChatSelectedAsset[] = [];
  for (const item of value) {
    if (!item || item.chain !== 'solana' || typeof item.symbol !== 'string'
      || typeof item.mint !== 'string') return [];
    const symbol = item.symbol.trim().toUpperCase();
    const mint = item.mint.trim();
    if (!symbol || symbol.length > 80 || !/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(mint)) return [];
    if (!result.some(asset => asset.symbol === symbol && asset.mint === mint)) {
      result.push({ chain: 'solana', symbol, mint });
    }
  }
  return result;
}
