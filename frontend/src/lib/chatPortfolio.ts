import type { WalletPortfolioResponse } from '../api/portfolio';
import { isSolanaPortfolioChain, portfolioSellAsset } from './portfolioSwapEntry.ts';

function nonNegativeNumber(value: unknown): number | null {
  if (typeof value !== 'string' && typeof value !== 'number') return null;
  if (typeof value === 'string' && !value.trim()) return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

export function chatPortfolioSummary(data: WalletPortfolioResponse) {
  const rows = Object.entries(data.by_chain_tokens ?? {})
    .filter(([chain]) => isSolanaPortfolioChain(chain))
    .flatMap(([chain, tokens]) => tokens.map((token, index) => ({
      ...token, id: `${chain}:${token.mint || token.kind}:${index}`,
      valueUsd: nonNegativeNumber(token.usd_estimate),
      sellAsset: portfolioSellAsset(chain, token),
    })))
    .filter(token => (nonNegativeNumber(token.amount_human) ?? 0) > 0)
    .sort((a, b) => Number(b.kind === 'native') - Number(a.kind === 'native')
      || (b.valueUsd ?? -1) - (a.valueUsd ?? -1));
  const priced = rows.filter(token => token.valueUsd !== null);
  const total = priced.reduce((sum, token) => sum + token.valueUsd!, 0);
  return {
    rows,
    totalUsd: priced.length && Number.isFinite(total) ? total : null,
    unpricedCount: rows.length - priced.length,
    positionCount: Object.entries(data.by_chain_positions ?? {})
      .filter(([chain]) => isSolanaPortfolioChain(chain))
      .reduce((count, [, positions]) => count + positions.length, 0),
  };
}

export function portfolioUsd(value: number | null): string {
  if (value === null) return '暂未计价';
  if (value > 0 && value < 0.01) return '< $0.01';
  return new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(value);
}
