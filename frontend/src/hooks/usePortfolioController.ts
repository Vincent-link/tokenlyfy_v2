import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  getWalletActivities,
  getWalletPortfolio,
  type PortfolioAnalytics,
  type PortfolioPositionRow,
  type PortfolioTokenRow,
  type WalletActivityRow,
  type WalletSyncStatus,
} from '../api/portfolio';
import { ACTIVITIES_TIMEOUT_MS, chainLabelFromKey, COLLAPSED_ACTIVITY_ROWS, COLLAPSED_TOKEN_ROWS, DUST_USD, parseUsdEstimate, shortAddress, solanaAddressFromUserId, sumUsdStructured, TokenDisplayRow } from '../components/portfolio/format';
import { useTradingContext } from '../context/TradingContext';
import { parseChainSummaryText } from '../lib/parsePortfolio';
import {
  mergeWalletActivities,
  selectWalletActivities,
  type ActivitySourceFilter,
} from '../lib/portfolioActivities';
import { shouldContinuePortfolioEnrichment } from '../lib/portfolioEnrichment';
import { buildPortfolioPnlPresentation } from '../lib/portfolioPnl';
import {
  buildPositionDisplayRows,
  formatPositionAmount,
  summarizePositionRows,
} from '../lib/portfolioPositions';
import { getPortfolioSwapDraft } from '../lib/portfolioSwapEntry';

/** Owns wallet/session requests and derives the portfolio view. */
export function usePortfolioController() {
  const navigate = useNavigate();
  const { userId, portfolioRefreshTick } = useTradingContext();
  const [summary, setSummary] = useState<string>('');
  const [byChain, setByChain] = useState<Record<string, string>>({});
  const [byChainTokens, setByChainTokens] = useState<Record<string, PortfolioTokenRow[]>>({});
  const [byChainPositions, setByChainPositions] = useState<
    Record<string, PortfolioPositionRow[]>
  >({});
  const [errors, setErrors] = useState<string[]>([]);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);
  const [fromCache, setFromCache] = useState<boolean>(true);
  const [portfolioSyncStatus, setPortfolioSyncStatus] = useState<WalletSyncStatus>('cached');
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [depositOpen, setDepositOpen] = useState(false);
  const [showDust, setShowDust] = useState(false);
  // Portfolio is an inventory view: show every non-dust asset by default.
  // Users can still collapse long wallets from the section-level control.
  const [tokensExpanded, setTokensExpanded] = useState(true);
  const [activities, setActivities] = useState<WalletActivityRow[]>([]);
  const [analytics, setAnalytics] = useState<PortfolioAnalytics | null>(null);
  const [activitySync, setActivitySync] = useState<NonNullable<import('../api/portfolio').WalletActivitiesResponse['sync']> | null>(null);
  const [activitySyncStatus, setActivitySyncStatus] = useState<WalletSyncStatus>('cached');
  const [activityAsOf, setActivityAsOf] = useState<string | null>(null);
  const [activitySourceFilter, setActivitySourceFilter] = useState<ActivitySourceFilter>('all');
  const [activitiesExpanded, setActivitiesExpanded] = useState(false);
  const [activitiesLoading, setActivitiesLoading] = useState(false);
  const [activitiesError, setActivitiesError] = useState<string | null>(null);
  const activitiesRequestRef = useRef<AbortController | null>(null);
  const activitiesRequestGenerationRef = useRef(0);
  const activitiesCountRef = useRef(0);

  const portfolioRequestRef = useRef<AbortController | null>(null);
  const portfolioGenerationRef = useRef(0);
  const ownerRef = useRef(userId);
  ownerRef.current = userId;
  const lastRefreshTickRef = useRef(portfolioRefreshTick);

  const load = useCallback(
    async (refresh: boolean, options?: { silent?: boolean }) => {
      if (!userId) return false;
      portfolioRequestRef.current?.abort();
      const controller = new AbortController();
      portfolioRequestRef.current = controller;
      const generation = ++portfolioGenerationRef.current;
      const current = () => generation === portfolioGenerationRef.current
        && ownerRef.current === userId && !controller.signal.aborted;
      setLoading(!options?.silent);
      setErr(null);
      try {
        const r = await getWalletPortfolio(userId, { refresh, signal: controller.signal, timeoutMs: 30_000 });
        if (!current()) return false;
        if (!r.ok || r.user_id !== userId) throw new Error(r.error || '持仓加载失败');
        setSummary(r.summary || '');
        setByChain(r.by_chain || {});
        setByChainTokens(r.by_chain_tokens || {});
        setByChainPositions(r.by_chain_positions || {});
        setErrors(r.errors || []);
        setSyncedAt(r.as_of ?? r.synced_at ?? null);
        setFromCache(r.from_cache ?? true);
        setPortfolioSyncStatus(r.sync_status ?? (r.from_cache ? 'cached' : 'fresh'));
        return true;
      } catch (e) {
        if (current()) {
          setPortfolioSyncStatus('error');
          setErr(e instanceof Error ? e.message : '持仓加载失败，请重试');
        }
        return false;
      } finally {
        if (current()) {
          portfolioRequestRef.current = null;
          setLoading(false);
        }
      }
    }, [userId],
  );

  const loadActivities = useCallback((options?: { backfill?: boolean; loadMore?: boolean; completeHistory?: boolean; replace?: boolean }) => {
    if (!userId?.startsWith('addr_sol_')) {
      setActivities([]);
      activitiesCountRef.current = 0;
      setActivitiesError(null);
      setAnalytics(null);
      setActivitySync(null);
      setActivitySyncStatus('empty');
      setActivityAsOf(null);
      return;
    }
    // The Solana history endpoint is relatively expensive. Do not let the
    // refresh interval stack another request on top of one already in flight.
    if (activitiesRequestRef.current && !options?.replace) return;
    activitiesRequestRef.current?.abort('reset');
    const controller = new AbortController();
    const requestGeneration = ++activitiesRequestGenerationRef.current;
    activitiesRequestRef.current = controller;
    const timeoutId = window.setTimeout(() => controller.abort('timeout'), ACTIVITIES_TIMEOUT_MS);
    setActivitiesLoading(true);
    setActivitiesError(null);
    getWalletActivities(userId, 100, {
      signal: controller.signal,
      backfill: options?.backfill,
      completeHistory: options?.completeHistory,
      offset: options?.loadMore ? activitiesCountRef.current : 0,
    })
      .then((r) => {
        if (controller.signal.aborted || ownerRef.current !== userId
          || activitiesRequestGenerationRef.current !== requestGeneration) return;
        if (!r.ok) {
          setActivitiesError(r.error || '活动加载失败');
          return;
        }
        setActivities((current) => {
          const merged = mergeWalletActivities(current, r.activities || []);
          activitiesCountRef.current = merged.length;
          return merged;
        });
        setAnalytics(r.analytics || null);
        setActivitySync(r.sync || null);
        setActivitySyncStatus(r.sync_status ?? (r.from_cache ? 'cached' : 'fresh'));
        setActivityAsOf(r.as_of ?? r.sync?.updated_at ?? null);
        if (r.sync_warning) setActivitiesError(r.sync_warning);
      })
      .catch((e) => {
        if (controller.signal.reason === 'reset' || ownerRef.current !== userId
          || activitiesRequestGenerationRef.current !== requestGeneration) {
          return;
        }
        setActivitySyncStatus('error');
        if (controller.signal.aborted) {
          setActivitiesError('链上活动响应超时，请点击重试');
        } else {
          setActivitiesError(String(e));
        }
      })
      .finally(() => {
        window.clearTimeout(timeoutId);
        if (
          activitiesRequestRef.current === controller
          && activitiesRequestGenerationRef.current === requestGeneration
        ) {
          activitiesRequestRef.current = null;
          setActivitiesLoading(false);
        }
      });
  }, [userId]);

  useEffect(() => () => {
    portfolioGenerationRef.current += 1;
    portfolioRequestRef.current?.abort();
    portfolioRequestRef.current = null;
    activitiesRequestGenerationRef.current += 1;
    activitiesRequestRef.current?.abort('reset');
    activitiesRequestRef.current = null;
    setActivitiesLoading(false);
  }, [userId]);

  useEffect(() => {
    if (!userId || activitiesLoading || activitiesError || !shouldContinuePortfolioEnrichment(analytics)) return;
    const timer = window.setTimeout(() => loadActivities({ completeHistory: true }), 30_000);
    return () => window.clearTimeout(timer);
  }, [userId, analytics, activitiesLoading, activitiesError, loadActivities]);

  useEffect(() => {
    setSummary('');
    setByChain({});
    setByChainTokens({});
    setByChainPositions({});
    setErrors([]);
    setSyncedAt(null);
    setFromCache(true);
    setErr(null);
    setLoading(false);
    setPortfolioSyncStatus('empty');
    setActivities([]);
    activitiesCountRef.current = 0;
    setAnalytics(null);
    setActivitySync(null);
    setActivitySyncStatus('empty');
    setActivityAsOf(null);
    setActivitiesError(null);
    setActivitiesLoading(false);
    if (!userId) return;
    let cancelled = false;
    // Hydrate once, then refresh; a user/trade refresh supersedes hydration.
    void load(false).then(applied => {
      if (applied && !cancelled) void load(true, { silent: true });
    });
    loadActivities();
    return () => { cancelled = true; };
  }, [userId, load, loadActivities]);

  useEffect(() => {
    if (!userId) return;
    const id = window.setInterval(() => {
      load(true, { silent: true });
      loadActivities();
    }, 60_000);
    return () => window.clearInterval(id);
  }, [userId, load, loadActivities]);

  useEffect(() => {
    if (lastRefreshTickRef.current === portfolioRefreshTick) return;
    lastRefreshTickRef.current = portfolioRefreshTick;
    if (!userId) return;
    void load(true, { silent: true });
    loadActivities({ replace: true });
  }, [portfolioRefreshTick, userId, load, loadActivities]);

  const filterStructuredTokenRows = useCallback(
    (rows: PortfolioTokenRow[]) => {
      if (showDust) return rows;
      return rows.filter((r) => {
        if (r.kind === 'native') return true;
        const u = parseUsdEstimate(r.usd_estimate);
        if (u === undefined) return true;
        return u >= DUST_USD;
      });
    },
    [showDust],
  );

  const chainEntries = Object.entries(byChain);
  const depositAddress = solanaAddressFromUserId(userId);
  const canDeposit = Boolean(depositAddress);
  const canSwap = Boolean(userId?.startsWith('addr_sol_'));
  const goToSwap = () => {
    navigate('/chat', { state: getPortfolioSwapDraft(byChainTokens) });
  };
  const tokenRows = useMemo<TokenDisplayRow[]>(() => {
    const rows: TokenDisplayRow[] = [];
    for (const [chainKey, tokens] of Object.entries(byChainTokens)) {
      const network = chainLabelFromKey(chainKey);
      for (const [index, row] of filterStructuredTokenRows(tokens).entries()) {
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

    for (const [chainKey, text] of chainEntries) {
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
  }, [byChainTokens, chainEntries, filterStructuredTokenRows, showDust]);

  const analyticsByMint = useMemo(() => {
    const entries = (analytics?.tokens || []).map((row) => [row.mint, row] as const);
    return new Map(entries);
  }, [analytics]);
  const pnlPresentation = useMemo(() => buildPortfolioPnlPresentation(analytics), [analytics]);

  const { visible: visibleActivities, displayed: displayedActivities } = useMemo(
    () => selectWalletActivities(
      activities,
      activitySourceFilter,
      activitiesExpanded,
      COLLAPSED_ACTIVITY_ROWS,
    ),
    [activities, activitySourceFilter, activitiesExpanded],
  );
  const displayedTokenRows = tokensExpanded
    ? tokenRows
    : tokenRows.slice(0, COLLAPSED_TOKEN_ROWS);

  const positionRows = useMemo(
    () => buildPositionDisplayRows(byChainPositions),
    [byChainPositions],
  );
  const positionSummary = useMemo(
    () => summarizePositionRows(positionRows),
    [positionRows],
  );
  const positionAmountSummary = positionSummary.assetTotals
    .map(({ symbol, amount }) => `${formatPositionAmount(amount)} ${symbol}`)
    .join(' + ');
  const positionHeading = positionSummary.assetTotals.length === 1
    ? `${positionSummary.assetTotals[0].symbol} 质押仓位`
    : '质押仓位';

  const refreshAfterStakeAction = useCallback(() => {
    void load(true, { silent: true });
    loadActivities({ replace: true });
  }, [load, loadActivities]);

  const tokenTotalUsd = sumUsdStructured(
    tokenRows.map((row) => ({
      kind: row.kind,
      symbol: row.symbol,
      name: row.name,
      amount_human: row.amount,
      usd_estimate: row.usd === undefined ? null : String(row.usd),
      logo_uri: row.logo,
      mint: null,
    })),
  );
  const positionTotalUsd = positionSummary.totalUsd;
  const sourceTokenCount = Object.values(byChainTokens).reduce((count, rows) => count + rows.length, 0);
  const hiddenTokenCount = Math.max(0, sourceTokenCount - tokenRows.length);
  const tokenListCanExpand = tokenRows.length > COLLAPSED_TOKEN_ROWS;
  const visibleAddress = depositAddress ? shortAddress(depositAddress) : '未连接';


  return {
    activities,
    activitiesError,
    activitiesExpanded,
    activitiesLoading,
    activityAsOf,
    activitySourceFilter,
    activitySync,
    activitySyncStatus,
    analytics,
    analyticsByMint,
    canDeposit,
    canSwap,
    depositAddress,
    depositOpen,
    displayedActivities,
    displayedTokenRows,
    err,
    errors,
    fromCache,
    goToSwap,
    hiddenTokenCount,
    load,
    loadActivities,
    loading,
    navigate,
    pnlPresentation,
    portfolioSyncStatus,
    positionAmountSummary,
    positionHeading,
    positionRows,
    positionTotalUsd,
    refreshAfterStakeAction,
    setActivitiesExpanded,
    setActivitySourceFilter,
    setDepositOpen,
    setShowDust,
    setTokensExpanded,
    showDust,
    summary,
    syncedAt,
    tokenListCanExpand,
    tokenRows,
    tokenTotalUsd,
    tokensExpanded,
    userId,
    visibleActivities,
    visibleAddress
  };
}

export type PortfolioController = ReturnType<typeof usePortfolioController>;
