import type { PortfolioAnalytics } from '../api/portfolio';

/** Missing acquisition cost requires user evidence, not an endless RPC loop. */
export function shouldContinuePortfolioEnrichment(analytics?: PortfolioAnalytics | null): boolean {
  if (!analytics) return false;
  return !analytics.history_complete
    || (analytics.enrichment?.pending_fee_count ?? 0) > 0
    || (analytics.enrichment?.pending_price_count ?? 0) > 0;
}
