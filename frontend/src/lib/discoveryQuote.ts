export interface DiscoveryQuoteAction {
  label: string;
  draftMessage: string;
}

/** Build a neutral exact-mint quote draft for any discovered Solana token. */
export function getDiscoveryQuoteAction(
  symbolRaw: string,
  mint: string,
): DiscoveryQuoteAction | null {
  const symbol = symbolRaw.trim().toUpperCase();
  if (!symbol || !mint.trim()) return null;
  if (symbol === 'SOL') {
    return {
      label: '预填 1 USDC → SOL 报价',
      draftMessage: `我想用 1 USDC 兑换 SOL（mint: ${mint}），请先检查风险并给我交易报价`,
    };
  }
  return {
    label: `预填 0.01 SOL → ${symbol} 报价`,
    draftMessage: `我想用 0.01 SOL 兑换 ${symbol}（mint: ${mint}），请先检查风险并给我交易报价`,
  };
}
