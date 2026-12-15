import type {
  PortfolioAnalytics,
  PortfolioPositionRow,
  PortfolioTokenRow,
  WalletActivityRow,
} from '../api/portfolio';
import {
  chainLabelFromKey,
  COLLAPSED_ACTIVITY_ROWS,
  COLLAPSED_TOKEN_ROWS,
  DUST_USD,
  parseUsdEstimate,
  sumUsdStructured,
  type TokenDisplayRow,
} from '../components/portfolio/format';
import { parseChainSummaryText } from './parsePortfolio';
import {
  selectWalletActivities,
  type ActivitySourceFilter,
} from './portfolioActivities';
import { buildPortfolioPnlPresentation } from './portfolioPnl';
import {
  buildPositionDisplayRows,
  formatPositionAmount,
  summarizePositionRows,
} from './portfolioPositions';

export function filterStructuredTokens(
  rows: PortfolioTokenRow[],
  showDust: boolean,
): PortfolioTokenRow[] {
  if (showDust) return rows;
  return rows.filter((row) => {
    if (row.kind === 'native') return true;
    const usd = parseUsdEstimate(row.usd_estimate);
    if (usd === undefined) return true;
    return usd >= DUST_USD;
  });
}

export function buildPortfolioTokenRows(
  byChainTokens: Record<string, PortfolioTokenRow[]>,
  byChain: Record<string, string>,
  showDust: boolean,
): TokenDisplayRow[] {
  const rows: TokenDisplayRow[] = [];
  for (const [chainKey, tokens] of Object.entries(byChainTokens)) {
    const network = chainLabelFromKey(chainKey);
    for (const [index, row] of filterStructuredTokens(tokens, showDust).entries()) {
      rows.push({
        id: `${chainKey}-${row.mint ?? row.symbol}-${index}`,
        chainKey,
        network,
        symbol: row.symbol || 'UNKNOWN',
        name: row.name || row.symbol || 'Unknown token',
        amount: row.amount_human,
        usd: parseUsdEstimate(row.usd_estimate),
        logo: row.logo_uri,
        mint: row.mint,
        kind: row.kind,
      });
    }
  }
  if (rows.length > 0) return rows;

  for (const [chainKey, text] of Object.entries(byChain)) {
    const network = chainLabelFromKey(chainKey);
    const parsed = parseChainSummaryText(text);
    for (const row of parsed.rows) {
      const usd = row.usd;
      if (!showDust && usd !== undefined && usd > 0 && usd < DUST_USD) continue;
      rows.push({
        id: `${chainKey}-${row.id}`,
        chainKey,
        network,
        symbol: row.label,
        name: row.label,
        amount: row.balance ?? row.sub ?? '',
        usd,
        kind: row.isNative ? 'native' : 'token',
      });
    }
  }
  return rows;
}

function hasPositiveTokenAmount(row: TokenDisplayRow): boolean {
  const numeric = Number.parseFloat(String(row.amount || '').replace(/,/g, ''));
  return Number.isFinite(numeric) && numeric > 0;
}

function sumTokenDisplayRowsUsd(rows: TokenDisplayRow[]): number {
  return sumUsdStructured(
    rows.map((row) => ({
      kind: row.kind,
      symbol: row.symbol,
      name: row.name,
      amount_human: row.amount,
      usd_estimate: row.usd === undefined ? null : String(row.usd),
      logo_uri: row.logo,
      mint: null,
    })),
  );
}

export function derivePortfolioView({
  byChain,
  byChainTokens,
  byChainPositions,
  activities,
  analytics,
  showDust,
  tokensExpanded,
  activitySourceFilter,
  activitiesExpanded,
}: {
  byChain: Record<string, string>;
  byChainTokens: Record<string, PortfolioTokenRow[]>;
  byChainPositions: Record<string, PortfolioPositionRow[]>;
  activities: WalletActivityRow[];
  analytics: PortfolioAnalytics | null;
  showDust: boolean;
  tokensExpanded: boolean;
  activitySourceFilter: ActivitySourceFilter;
  activitiesExpanded: boolean;
}) {
  const allTokenRows = buildPortfolioTokenRows(byChainTokens, byChain, true);
  const filteredTokenRows = showDust
    ? allTokenRows
    : buildPortfolioTokenRows(byChainTokens, byChain, false);
  // Do not hide a user's only positive holdings behind the dust filter (e.g. a
  // small wallet with 0 SOL and $0.31 of a token); fold dust only when at least
  // one positive non-dust asset remains visible.
  const keepSmallHoldingsVisible =
    !showDust
    && allTokenRows.some(hasPositiveTokenAmount)
    && !filteredTokenRows.some(hasPositiveTokenAmount);
  const tokenRows = keepSmallHoldingsVisible ? allTokenRows : filteredTokenRows;
  const displayedTokenRows = tokensExpanded
    ? tokenRows
    : tokenRows.slice(0, COLLAPSED_TOKEN_ROWS);
  const analyticsByMint = new Map(
    (analytics?.tokens || []).map((row) => [row.mint, row] as const),
  );
  const pnlPresentation = buildPortfolioPnlPresentation(analytics);
  const { visible: visibleActivities, displayed: displayedActivities } =
    selectWalletActivities(
      activities,
      activitySourceFilter,
      activitiesExpanded,
      COLLAPSED_ACTIVITY_ROWS,
    );
  const positionRows = buildPositionDisplayRows(byChainPositions);
  const positionSummary = summarizePositionRows(positionRows);
  const positionAmountSummary = positionSummary.assetTotals
    .map(({ symbol, amount }) => `${formatPositionAmount(amount)} ${symbol}`)
    .join(' + ');
  const positionHeading =
    positionSummary.assetTotals.length === 1
      ? `${positionSummary.assetTotals[0].symbol} 质押仓位`
      : '质押仓位';
  // Total wallet value must always include every priced token even when dust
  // rows are folded in the table, matching the chat portfolio summary card.
  const tokenTotalUsd = sumTokenDisplayRowsUsd(allTokenRows);
  const hiddenTokenCount = Math.max(0, allTokenRows.length - tokenRows.length);
  const tokenListCanExpand = tokenRows.length > COLLAPSED_TOKEN_ROWS;

  return {
    analyticsByMint,
    displayedActivities,
    displayedTokenRows,
    hiddenTokenCount,
    pnlPresentation,
    positionAmountSummary,
    positionHeading,
    positionRows,
    positionTotalUsd: positionSummary.totalUsd,
    tokenListCanExpand,
    tokenRows,
    tokenTotalUsd,
    visibleActivities,
  };
}
