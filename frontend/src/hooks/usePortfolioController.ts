import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ApiRequestAbortedError } from '../api/client';
import {
  getWalletActivities,
  getWalletPortfolio,
  type PortfolioAnalytics,
  type PortfolioPositionRow,
  type PortfolioTokenRow,
  type WalletActivitiesResponse,
  type WalletActivityRow,
  type WalletSyncStatus,
} from '../api/portfolio';
import {
  ACTIVITIES_TIMEOUT_MS,
  shortAddress,
  solanaAddressFromUserId,
} from '../components/portfolio/format';
import { useAuthContext, useRefreshSignals } from '../context/TradingContext';
import { useI18n } from '../i18n/I18nContext';
import {
  mergeWalletActivities,
  type ActivitySourceFilter,
} from '../lib/portfolioActivities';
import { derivePortfolioView } from '../lib/portfolioDerivedView';
import { shouldContinuePortfolioEnrichment } from '../lib/portfolioEnrichment';
import { getPortfolioSwapDraft } from '../lib/portfolioSwapEntry';

/** Owns wallet/session requests and delegates view derivation to pure helpers. */
export function usePortfolioController() {
  const navigate = useNavigate();
  const { userId } = useAuthContext();
  const { pick } = useI18n();
  const pickRef = useRef(pick);
  pickRef.current = pick;
  const { portfolioRefreshTick } = useRefreshSignals();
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
  const [tokensExpanded, setTokensExpanded] = useState(true);
  const [activities, setActivities] = useState<WalletActivityRow[]>([]);
  const [analytics, setAnalytics] = useState<PortfolioAnalytics | null>(null);
  const [activitySync, setActivitySync] = useState<
    NonNullable<WalletActivitiesResponse['sync']> | null
  >(null);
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
      portfolioRequestRef.current?.abort(new ApiRequestAbortedError('manual'));
      const controller = new AbortController();
      portfolioRequestRef.current = controller;
      const generation = ++portfolioGenerationRef.current;
      const current = () =>
        generation === portfolioGenerationRef.current
        && ownerRef.current === userId
        && !controller.signal.aborted;
      setLoading(!options?.silent);
      setErr(null);
      try {
        const r = await getWalletPortfolio(userId, {
          refresh,
          signal: controller.signal,
          timeoutMs: 30_000,
        });
        if (!current()) return false;
        if (!r.ok || r.user_id !== userId) {
          throw new Error(r.error || pickRef.current('持仓加载失败', 'Failed to load portfolio'));
        }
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
          setErr(
            e instanceof Error
              ? e.message
              : pickRef.current('持仓加载失败，请重试', 'Failed to load portfolio. Please retry.'),
          );
        }
        return false;
      } finally {
        if (current()) {
          portfolioRequestRef.current = null;
          setLoading(false);
        }
      }
    },
    [userId],
  );

  const loadActivities = useCallback(
    (options?: {
      backfill?: boolean;
      loadMore?: boolean;
      completeHistory?: boolean;
      replace?: boolean;
    }) => {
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
      if (activitiesRequestRef.current && !options?.replace) return;
      activitiesRequestRef.current?.abort('reset');
      const controller = new AbortController();
      const requestGeneration = ++activitiesRequestGenerationRef.current;
      activitiesRequestRef.current = controller;
      const timeoutId = window.setTimeout(
        () => controller.abort('timeout'),
        ACTIVITIES_TIMEOUT_MS,
      );
      setActivitiesLoading(true);
      setActivitiesError(null);
      getWalletActivities(userId, 100, {
        signal: controller.signal,
        backfill: options?.backfill,
        completeHistory: options?.completeHistory,
        offset: options?.loadMore ? activitiesCountRef.current : 0,
      })
        .then((r) => {
          if (
            controller.signal.aborted
            || ownerRef.current !== userId
            || activitiesRequestGenerationRef.current !== requestGeneration
          ) {
            return;
          }
          if (!r.ok) {
            setActivitiesError(
              r.error || pickRef.current('活动加载失败', 'Failed to load activity'),
            );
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
          if (
            controller.signal.reason === 'reset'
            || ownerRef.current !== userId
            || activitiesRequestGenerationRef.current !== requestGeneration
          ) {
            return;
          }
          setActivitySyncStatus('error');
          setActivitiesError(
            controller.signal.aborted
              ? pickRef.current(
                '链上活动响应超时，请点击重试',
                'On-chain activity timed out. Click retry.',
              )
              : String(e),
          );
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
    },
    [userId],
  );

  useEffect(() => () => {
    portfolioGenerationRef.current += 1;
    portfolioRequestRef.current?.abort(new ApiRequestAbortedError('manual'));
    portfolioRequestRef.current = null;
    activitiesRequestGenerationRef.current += 1;
    activitiesRequestRef.current?.abort('reset');
    activitiesRequestRef.current = null;
    setActivitiesLoading(false);
  }, [userId]);

  useEffect(() => {
    if (
      !userId
      || activitiesLoading
      || activitiesError
      || !shouldContinuePortfolioEnrichment(analytics)
    ) {
      return;
    }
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
    void load(false).then((applied) => {
      if (applied && !cancelled) void load(true, { silent: true });
    });
    loadActivities();
    return () => {
      cancelled = true;
    };
  }, [userId, load, loadActivities]);

  useEffect(() => {
    if (!userId) return;
    const id = window.setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return;
      void load(true, { silent: true });
      loadActivities();
    }, 60_000);
    if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
      return () => window.clearInterval(id);
    }
    const handleVisibilityChange = () => {
      if (!document.hidden) {
        void load(true, { silent: true });
        loadActivities();
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      window.clearInterval(id);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [userId, load, loadActivities]);

  useEffect(() => {
    if (lastRefreshTickRef.current === portfolioRefreshTick) return;
    lastRefreshTickRef.current = portfolioRefreshTick;
    if (!userId) return;
    void load(true, { silent: true });
    loadActivities({ replace: true });
  }, [portfolioRefreshTick, userId, load, loadActivities]);

  const depositAddress = solanaAddressFromUserId(userId);
  const canDeposit = Boolean(depositAddress);
  const canSwap = Boolean(userId?.startsWith('addr_sol_'));
  const goToSwap = () => {
    navigate('/chat', { state: getPortfolioSwapDraft(byChainTokens) });
  };

  const derived = useMemo(
    () =>
      derivePortfolioView({
        byChain,
        byChainTokens,
        byChainPositions,
        activities,
        analytics,
        showDust,
        tokensExpanded,
        activitySourceFilter,
        activitiesExpanded,
      }),
    [
      byChain,
      byChainTokens,
      byChainPositions,
      activities,
      analytics,
      showDust,
      tokensExpanded,
      activitySourceFilter,
      activitiesExpanded,
    ],
  );

  const refreshAfterStakeAction = useCallback(() => {
    void load(true, { silent: true });
    loadActivities({ replace: true });
  }, [load, loadActivities]);

  const visibleAddress = depositAddress ? shortAddress(depositAddress) : pick('未连接', 'Not connected');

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
    ...derived,
    canDeposit,
    canSwap,
    depositAddress,
    depositOpen,
    err,
    errors,
    fromCache,
    goToSwap,
    load,
    loadActivities,
    loading,
    navigate,
    portfolioSyncStatus,
    refreshAfterStakeAction,
    setActivitiesExpanded,
    setActivitySourceFilter,
    setDepositOpen,
    setShowDust,
    setTokensExpanded,
    showDust,
    summary,
    syncedAt,
    tokensExpanded,
    userId,
    visibleAddress,
  };
}

export type PortfolioController = ReturnType<typeof usePortfolioController>;
