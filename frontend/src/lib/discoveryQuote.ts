import { getLocale, localizeDiscoveryRiskText, type Locale } from '../i18n/index.ts';
import { normalizeChatAssets, type ChatSelectedAsset } from './chatAssets.ts';

export { localizeDiscoveryRiskText };

export interface DiscoveryQuoteAction {
  label: string;
  draftMessage: string;
  selected_assets: ChatSelectedAsset[];
}

export interface DiscoveryCompareAction {
  label: string;
  draftMessage: string;
  selected_assets: ChatSelectedAsset[];
}

/** Select the receiving asset without inventing a payment asset or amount. */
export function getDiscoveryQuoteAction(
  symbolRaw: string,
  mint: string,
  locale: Locale = getLocale(),
): DiscoveryQuoteAction | null {
  const symbol = symbolRaw.trim().toUpperCase();
  const selected_assets = normalizeChatAssets([{ chain: 'solana', symbol, mint: mint.trim() }]);
  if (selected_assets.length === 0) return null;
  if (locale === 'en') {
    return {
      label: `Quote Buy ${symbol}`,
      draftMessage: `I want to buy ${symbol} — let me pick the payment token and amount before quoting`,
      selected_assets,
    };
  }
  return {
    label: `预填买入 ${symbol}`,
    draftMessage: `我想买入 ${symbol}，请先让我选择付款资产和数量，再获取报价`,
    selected_assets,
  };
}

/** Build a deep comparison chat action for two distinct Solana tokens. */
export function getDiscoveryCompareAction(
  first: { symbol: string; mint: string },
  second: { symbol: string; mint: string },
  locale: Locale = getLocale(),
): DiscoveryCompareAction | null {
  const firstSym = first.symbol.trim().toUpperCase();
  const secondSym = second.symbol.trim().toUpperCase();
  const selected_assets = normalizeChatAssets([
    { chain: 'solana', symbol: firstSym, mint: first.mint.trim() },
    { chain: 'solana', symbol: secondSym, mint: second.mint.trim() },
  ]);
  if (selected_assets.length !== 2) return null;
  const [a, b] = selected_assets;
  if (locale === 'en') {
    return {
      label: `Compare ${a.symbol} vs ${b.symbol}`,
      draftMessage: `Compare ${a.symbol} and ${b.symbol} on-chain technical checks, liquidity, holder concentration, and market risk`,
      selected_assets,
    };
  }
  return {
    label: `对比 ${a.symbol} vs ${b.symbol}`,
    draftMessage: `请用链上数据对比 ${a.symbol} 和 ${b.symbol} 的技术检查、流动性、持仓集中度和市场风险`,
    selected_assets,
  };
}
