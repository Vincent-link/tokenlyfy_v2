import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  getWalletActivities,
  getWalletPortfolio,
  type PortfolioAnalytics,
  type PortfolioPositionRow,
  type PortfolioTokenRow,
  type WalletActivityRow,
} from '../api/portfolio';
import { useTradingContext } from '../context/TradingContext';
import { useActiveWalletConnection } from '../hooks/useActiveWallet';
import { parseChainSummaryText } from '../lib/parsePortfolio';
import {
  selectWalletActivities,
  type ActivitySourceFilter,
} from '../lib/portfolioActivities';
import { DepositModal } from './DepositModal';
import { TokenAvatar } from './TokenAvatar';

const DUST_USD = 1;
const COLLAPSED_TOKEN_ROWS = 5;
const COLLAPSED_ACTIVITY_ROWS = 5;
const SOL_MINT = 'So11111111111111111111111111111111111111112';
const ACTIVITIES_TIMEOUT_MS = 25_000;

function chainLabelFromKey(chainKey: string): string {
  if (chainKey.startsWith('solana')) return 'Solana';
  if (chainKey.includes('eip155:1')) return 'Ethereum';
  if (chainKey.includes('eip155:56')) return 'BSC';
  if (chainKey.includes('eip155:137')) return 'Polygon';
  return '链上';
}

function parseUsdEstimate(s?: string | null): number | undefined {
  if (s == null || s === '') return undefined;
  const v = parseFloat(String(s).replace(/,/g, ''));
  return Number.isFinite(v) ? v : undefined;
}

function sumUsdStructured(rows: PortfolioTokenRow[]): number {
  return rows.reduce((s, r) => s + (parseUsdEstimate(r.usd_estimate) ?? 0), 0);
}

function solanaAddressFromUserId(userId?: string): string {
  if (!userId?.startsWith('addr_sol_')) return '';
  return userId.slice('addr_sol_'.length);
}

function formatUsd(value: number): string {
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function formatSignedUsd(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${formatUsd(value)}`;
}

function formatTokenPrice(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const digits = value >= 1 ? 2 : value >= 0.01 ? 4 : 8;
  return `$${value.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: digits })}`;
}

function sourceLabel(source?: string): string {
  if (source === 'noa_assisted') return 'Noa 辅助';
  if (source === 'external') return '外部操作';
  if (source === 'imported') return '外部转入';
  if (source === 'mixed') return '混合来源';
  return '待识别';
}

function sourceClass(source?: string): string {
  return `portfolio-source-badge source-${source || 'unknown'}`;
}

function formatAmount(value?: string | null, symbol?: string): string {
  if (!value) return '—';
  return symbol ? `${value} ${symbol}` : value;
}

function shortAddress(address: string): string {
  if (address.length <= 16) return address;
  return `${address.slice(0, 8)}...${address.slice(-6)}`;
}

const GAS_RESERVE_SOL = 0.01;
const DEFAULT_SWAP_FRACTION = 0.25;
const DEFAULT_SWAP_CAP_SOL = 1;

/** Default SOL→USDC: ~25% of spendable (bal − gas), capped; else 0.1. */
function defaultSwapAmountSol(byChainTokens: Record<string, PortfolioTokenRow[]>): string {
  for (const [chainKey, tokens] of Object.entries(byChainTokens)) {
    if (!chainKey.startsWith('solana')) continue;
    const native = tokens.find(
      (t) => t.kind === 'native' && (!t.symbol || t.symbol.toUpperCase() === 'SOL'),
    );
    if (!native?.amount_human) continue;
    const bal = parseFloat(String(native.amount_human).replace(/,/g, ''));
    if (!Number.isFinite(bal) || bal <= GAS_RESERVE_SOL) continue;
    const spendable = bal - GAS_RESERVE_SOL;
    if (spendable < 0.001) continue;
    const amt = Math.min(spendable * DEFAULT_SWAP_FRACTION, DEFAULT_SWAP_CAP_SOL);
    if (amt < 0.001) continue;
    const rounded = Math.floor(amt * 1e6) / 1e6;
    return String(rounded);
  }
  return '0.1';
}

function relativeSyncLabel(value: string | null): string {
  if (!value) return '尚未同步';
  const ts = Date.parse(value);
  if (!Number.isFinite(ts)) return value;
  const diff = Math.max(0, Date.now() - ts);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return '刚刚同步';
  if (minutes < 60) return `${minutes} 分钟前同步`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前同步`;
  return new Date(value).toLocaleString();
}

function formatActivityTime(iso?: string | null, blockTime?: number | null): string {
  if (iso) {
    const ts = Date.parse(iso);
    if (Number.isFinite(ts)) return new Date(ts).toLocaleString();
  }
  if (blockTime != null && Number.isFinite(blockTime)) {
    return new Date(blockTime * 1000).toLocaleString();
  }
  return '—';
}

const ACTIVITY_TYPE_LABEL: Record<string, string> = {
  Swap: '兑换',
  Send: '转账',
  Stake: '质押',
  Failed: '失败',
  Transaction: '交易',
};

interface TokenDisplayRow {
  id: string;
  chainKey: string;
  network: string;
  symbol: string;
  name: string;
  amount: string;
  usd?: number;
  logo?: string | null;
  mint?: string | null;
  kind: 'native' | 'token';
}

interface PositionDisplayRow {
  id: string;
  network: string;
  title: string;
  subtitle: string;
  amount: string;
  usd?: number;
  apy?: string | null;
  status?: string;
}

interface PortfolioActivitySectionProps {
  activities: WalletActivityRow[];
  visibleActivities: WalletActivityRow[];
  displayedActivities: WalletActivityRow[];
  sourceFilter: ActivitySourceFilter;
  expanded: boolean;
  loading: boolean;
  error: string | null;
  canLoad: boolean;
  onFilterChange: (filter: ActivitySourceFilter) => void;
  onToggleExpanded: () => void;
  onRefresh: () => void;
}

function PortfolioActivitySection({
  activities,
  visibleActivities,
  displayedActivities,
  sourceFilter,
  expanded,
  loading,
  error,
  canLoad,
  onFilterChange,
  onToggleExpanded,
  onRefresh,
}: PortfolioActivitySectionProps) {
  const canExpand = visibleActivities.length > COLLAPSED_ACTIVITY_ROWS;
  const isInitialLoading = loading && activities.length === 0;

  return (
    <section id="portfolio-activity-section" className="portfolio-activity-section" aria-labelledby="portfolio-activity-title">
      <div className="portfolio-section-head portfolio-position-head">
        <div>
          <h3 id="portfolio-activity-title" className="portfolio-section-title">
            最近活动{isInitialLoading ? '' : `（${visibleActivities.length}）`}
          </h3>
          <p className="portfolio-section-note">
            {isInitialLoading
              ? '正在同步链上记录…'
              : `已同步 ${activities.length} 条；按链上签名核验来源，Noa 不会把外部钱包操作算成自己的交易。`}
          </p>
        </div>
        <div className="portfolio-activity-actions">
          <div className="portfolio-source-filter" role="group" aria-label="交易来源筛选">
            <button type="button" className={sourceFilter === 'all' ? 'active' : ''} onClick={() => onFilterChange('all')}>全部</button>
            <button type="button" className={sourceFilter === 'noa' ? 'active' : ''} onClick={() => onFilterChange('noa')}>Noa 辅助</button>
            <button type="button" className={sourceFilter === 'external' ? 'active' : ''} onClick={() => onFilterChange('external')}>外部操作</button>
          </div>
          <button
            type="button"
            className="portfolio-refresh-btn"
            disabled={loading}
            onClick={onRefresh}
          >
            {loading ? '同步中…' : error ? '重试' : '刷新'}
          </button>
        </div>
      </div>

      <div
        className="portfolio-activity-card"
        data-activity-count={activities.length}
        data-rendered-count={displayedActivities.length}
      >
        <div className="portfolio-activity-list" aria-label="最近链上活动">
          <div className="portfolio-activity-list-head" aria-hidden="true">
            <span>类型</span>
            <span>详情</span>
            <span>来源</span>
            <span>时间</span>
            <span>状态</span>
          </div>

          {displayedActivities.map((row, index) => {
            const signature = typeof row.signature === 'string' ? row.signature : '';
            const detail = row.detail || (signature ? `${signature.slice(0, 8)}…` : '查看链上交易');
            const rowKey = row.id || signature || `${row.type || 'transaction'}-${row.block_time ?? row.time ?? index}-${index}`;
            return (
              <article className="portfolio-activity-list-row" key={rowKey}>
                <span className="portfolio-activity-type">{ACTIVITY_TYPE_LABEL[row.type] || row.type || '交易'}</span>
                <span className="portfolio-activity-detail">
                  {row.explorer_url ? (
                    <a href={row.explorer_url} target="_blank" rel="noreferrer" className="portfolio-activity-link">
                      {detail}
                    </a>
                  ) : detail}
                </span>
                <span><span className={sourceClass(row.source)}>{row.source_label || sourceLabel(row.source)}</span></span>
                <time className="portfolio-num" dateTime={row.time || undefined}>{formatActivityTime(row.time, row.block_time)}</time>
                <span>
                  <span className={row.status === 'Success' ? 'position-status position-status-active' : 'position-status'}>
                    {row.status === 'Success' ? '成功' : row.status === 'Failed' ? '失败' : row.status || '未知'}
                  </span>
                </span>
              </article>
            );
          })}
        </div>

        {isInitialLoading && <div className="portfolio-empty-row">正在拉取链上活动…</div>}
        {!isInitialLoading && activities.length === 0 && (
          <div className="portfolio-empty-row">
            {error
              ? `活动加载失败：${error}`
              : canLoad
                ? '暂无近期链上活动。完成兑换后可在此查看 Swap 记录。'
                : '仅 Solana 钱包可查看链上活动。'}
          </div>
        )}
        {!isInitialLoading && activities.length > 0 && displayedActivities.length === 0 && (
          <div className="portfolio-empty-row">
            {visibleActivities.length === 0
              ? '当前筛选条件下没有交易。'
              : `已获取 ${visibleActivities.length} 条活动，但列表生成异常，请点击刷新。`}
          </div>
        )}
        {!isInitialLoading && activities.length > 0 && error && (
          <div className="portfolio-inline-warning" role="status">
            上次同步失败：{error}。当前显示最近一次成功结果。
          </div>
        )}
        {canExpand && (
          <button
            type="button"
            className="portfolio-token-expand"
            aria-expanded={expanded}
            onClick={onToggleExpanded}
          >
            {expanded ? '收起活动记录 ↑' : `查看全部 ${visibleActivities.length} 条活动 ↓`}
          </button>
        )}
      </div>
    </section>
  );
}

export function Portfolio() {
  const navigate = useNavigate();
  const { userId, syncWalletNow, portfolioRefreshTick } = useTradingContext();
  const wallet = useActiveWalletConnection();
  const [summary, setSummary] = useState<string>('');
  const [byChain, setByChain] = useState<Record<string, string>>({});
  const [byChainTokens, setByChainTokens] = useState<Record<string, PortfolioTokenRow[]>>({});
  const [byChainPositions, setByChainPositions] = useState<
    Record<string, PortfolioPositionRow[]>
  >({});
  const [errors, setErrors] = useState<string[]>([]);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);
  const [fromCache, setFromCache] = useState<boolean>(true);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [depositOpen, setDepositOpen] = useState(false);
  const [showDust, setShowDust] = useState(false);
  // Portfolio is an inventory view: show every non-dust asset by default.
  // Users can still collapse long wallets from the section-level control.
  const [tokensExpanded, setTokensExpanded] = useState(true);
  const [activities, setActivities] = useState<WalletActivityRow[]>([]);
  const [analytics, setAnalytics] = useState<PortfolioAnalytics | null>(null);
  const [activitySourceFilter, setActivitySourceFilter] = useState<ActivitySourceFilter>('all');
  const [activitiesExpanded, setActivitiesExpanded] = useState(false);
  const [activitiesLoading, setActivitiesLoading] = useState(false);
  const [activitiesError, setActivitiesError] = useState<string | null>(null);
  const activitiesRequestRef = useRef<AbortController | null>(null);
  const activitiesRequestGenerationRef = useRef(0);

  const load = useCallback(
    (refresh: boolean, options?: { silent?: boolean }) => {
      if (!userId) return;
      if (!options?.silent) setLoading(true);
      if (!options?.silent) setErr(null);
      getWalletPortfolio(userId, { refresh })
        .then((r) => {
          if (!r.ok) {
            setErr(r.error || '加载失败');
            return;
          }
          setSummary(r.summary || '');
          setByChain(r.by_chain || {});
          setByChainTokens(r.by_chain_tokens || {});
          setByChainPositions(r.by_chain_positions || {});
          setErrors(r.errors || []);
          setSyncedAt(r.synced_at ?? null);
          setFromCache(r.from_cache ?? true);
        })
        .catch((e) => setErr(String(e)))
        .finally(() => {
          if (!options?.silent) setLoading(false);
        });
    },
    [userId],
  );

  const loadActivities = useCallback(() => {
    if (!userId?.startsWith('addr_sol_')) {
      setActivities([]);
      setActivitiesError(null);
      setAnalytics(null);
      return;
    }
    // The Solana history endpoint is relatively expensive. Do not let the
    // refresh interval stack another request on top of one already in flight.
    if (activitiesRequestRef.current) return;
    const controller = new AbortController();
    const requestGeneration = ++activitiesRequestGenerationRef.current;
    activitiesRequestRef.current = controller;
    const timeoutId = window.setTimeout(() => controller.abort('timeout'), ACTIVITIES_TIMEOUT_MS);
    setActivitiesLoading(true);
    setActivitiesError(null);
    getWalletActivities(userId, 50, { signal: controller.signal })
      .then((r) => {
        if (!r.ok) {
          setActivitiesError(r.error || '活动加载失败');
          return;
        }
        setActivities(r.activities || []);
        setAnalytics(r.analytics || null);
      })
      .catch((e) => {
        if (controller.signal.reason === 'reset') {
          return;
        }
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
    activitiesRequestGenerationRef.current += 1;
    activitiesRequestRef.current?.abort('reset');
    activitiesRequestRef.current = null;
    setActivitiesLoading(false);
  }, [userId]);

  useEffect(() => {
    if (!userId) {
      setSummary('');
      setByChain({});
      setByChainTokens({});
      setByChainPositions({});
      setErrors([]);
      setSyncedAt(null);
      setActivities([]);
      setAnalytics(null);
      setActivitiesError(null);
      setActivitiesLoading(false);
      return;
    }
    let cancelled = false;
    (async () => {
      await syncWalletNow();
      if (cancelled) return;
      load(false);
      loadActivities();
      window.setTimeout(() => {
        if (!cancelled) load(true, { silent: true });
      }, 500);
    })();
    return () => {
      cancelled = true;
    };
  }, [userId, syncWalletNow, load, loadActivities]);

  useEffect(() => {
    if (!userId) return;
    const id = window.setInterval(() => {
      load(true, { silent: true });
      loadActivities();
    }, 60_000);
    return () => window.clearInterval(id);
  }, [userId, load, loadActivities]);

  /** Phase 2.5：Arena swap 成功后 invalidate，静默刷新持仓与活动 */
  useEffect(() => {
    if (!userId || portfolioRefreshTick <= 0) return;
    load(true, { silent: true });
    loadActivities();
    void syncWalletNow().then(() => load(true, { silent: true })).catch(() => undefined);
  }, [portfolioRefreshTick, userId, load, loadActivities, syncWalletNow]);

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
  const depositAddress = wallet.address || solanaAddressFromUserId(userId);
  const canDeposit = Boolean(depositAddress);
  const canSwap = Boolean(userId?.startsWith('addr_sol_'));
  const goToSwap = () => {
    const amt = defaultSwapAmountSol(byChainTokens);
    navigate('/chat', { state: { draftMessage: `用 ${amt} SOL 换 USDC` } });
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

  const positionRows = useMemo<PositionDisplayRow[]>(() => {
    const rows: PositionDisplayRow[] = [];
    for (const [chainKey, positions] of Object.entries(byChainPositions)) {
      const network = chainLabelFromKey(chainKey);
      for (const [index, position] of positions.entries()) {
        rows.push({
          id: `${chainKey}-pos-${index}`,
          network,
          title: position.title || 'SOL',
          subtitle: position.subtitle || `${network} · Staking`,
          amount: position.amount_human ? `${position.amount_human} SOL` : '—',
          usd: parseUsdEstimate(position.usd_estimate),
          apy: position.apy_percent,
          status: position.status,
        });
      }
    }
    return rows;
  }, [byChainPositions]);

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
  const positionTotalUsd = positionRows.reduce((sum, row) => sum + (row.usd ?? 0), 0);
  const sourceTokenCount = Object.values(byChainTokens).reduce((count, rows) => count + rows.length, 0);
  const hiddenTokenCount = Math.max(0, sourceTokenCount - tokenRows.length);
  const tokenListCanExpand = tokenRows.length > COLLAPSED_TOKEN_ROWS;
  const visibleAddress = depositAddress ? shortAddress(depositAddress) : '未连接';

  if (!userId) {
    return (
      <div className="panel muted dark-panel">
        <p>请先连接钱包并同步，以查看资产组合。</p>
        <p className="subtle">请安装 Phantom 或 Backpack，并点击右上角登录。</p>
      </div>
    );
  }

  return (
    <div className="panel portfolio-page portfolio-elsa dark-panel">
      <div className="portfolio-page-head">
        <div>
          <h2 className="panel-title portfolio-title">投资组合</h2>
          <p className="portfolio-sync-line">
            {loading ? '正在同步链上资产...' : relativeSyncLabel(syncedAt)}
            {fromCache ? ' · 显示缓存' : ' · 已更新'}
          </p>
        </div>
        <div className="portfolio-head-actions">
          <span className="portfolio-address-pill" title={depositAddress || undefined}>
            {visibleAddress}
          </span>
          <button type="button" className="portfolio-icon-btn" title="后台同步" disabled={loading} onClick={() => load(true)}>
            {loading ? '同步中' : '↻'}
          </button>
          <button type="button" className="portfolio-icon-btn" disabled={!canDeposit} onClick={() => setDepositOpen(true)}>
            充值
          </button>
          <button
            type="button"
            className="portfolio-icon-btn portfolio-swap-btn"
            disabled={!canSwap}
            title={canSwap ? '去对话兑换（预填 SOL→USDC）' : '仅 Solana 钱包可用'}
            onClick={goToSwap}
          >
            兑换
          </button>
        </div>
      </div>
      {err && <p className="error-text">{err}</p>}
      {errors.length > 0 && (
        <div className="warn-box dark-warn">
          <strong>提示：</strong>
          {errors.join('；')}
        </div>
      )}

      <section className="portfolio-pnl-overview" aria-label="投资组合概览">
        <div className="portfolio-pnl-card">
          <span>链上资产价值</span>
          <strong>{formatUsd(tokenTotalUsd + positionTotalUsd)}</strong>
        </div>
        <div className="portfolio-pnl-card">
          <span>未实现盈亏（已知成本持仓）</span>
          <strong className={(analytics?.summary.unrealized_pnl_usd || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'}>
            {analytics ? formatSignedUsd(analytics.summary.unrealized_pnl_usd) : '同步中…'}
          </strong>
          <small>仅计算仍持有且成本可识别的部分</small>
        </div>
        <div className="portfolio-pnl-card">
          <span>已识别已实现盈亏</span>
          <strong className={(analytics?.summary.realized_pnl_usd || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'}>
            {analytics ? formatSignedUsd(analytics.summary.realized_pnl_usd) : '同步中…'}
          </strong>
          <small>
            钱包整体 · 已同步 {analytics?.history_transaction_count ?? '—'} 笔交易
          </small>
        </div>
        <div className="portfolio-pnl-card portfolio-pnl-card-noa">
          <span>Noa 辅助持仓价值</span>
          <strong>{analytics ? formatUsd(analytics.summary.noa_assisted_position_value_usd) : '同步中…'}</strong>
          <small>当前价值，不代表 Noa 已实现收益</small>
        </div>
      </section>
      {analytics && (
        <div className="portfolio-analytics-note" role="note">
          <strong>盈亏计算前提：</strong>
          当前为钱包整体口径，包含 Noa 辅助和外部操作；使用最近同步的 {analytics.history_transaction_count} 笔链上记录及加权平均成本。
          仅稳定币成交等能够确认美元成本的部分参与计算；空投、外部转入和同步范围之前的未知成本不计入，因此不是钱包全历史盈亏或税务报告。
        </div>
      )}

      <PortfolioActivitySection
        activities={activities}
        visibleActivities={visibleActivities}
        displayedActivities={displayedActivities}
        sourceFilter={activitySourceFilter}
        expanded={activitiesExpanded}
        loading={activitiesLoading}
        error={activitiesError}
        canLoad={canSwap}
        onFilterChange={(filter) => {
          setActivitySourceFilter(filter);
          setActivitiesExpanded(false);
        }}
        onToggleExpanded={() => setActivitiesExpanded((value) => !value)}
        onRefresh={loadActivities}
      />

      <div className="portfolio-section-head">
        <div>
          <h3 className="portfolio-section-title">代币（{tokenRows.length}）</h3>
          {hiddenTokenCount > 0 && (
            <p className="portfolio-section-note">另有 {hiddenTokenCount} 个小额资产已折叠</p>
          )}
        </div>
        <div className="portfolio-token-controls">
          {tokenListCanExpand && (
            <button
              type="button"
              className="portfolio-list-toggle"
              aria-controls="portfolio-token-list"
              aria-expanded={tokensExpanded}
              onClick={() => setTokensExpanded((value) => !value)}
            >
              {tokensExpanded ? '收起' : `展开全部（${tokenRows.length}）`}
              <span aria-hidden>{tokensExpanded ? '↑' : '↓'}</span>
            </button>
          )}
          <label className="portfolio-dust-toggle">
            <input type="checkbox" checked={showDust} onChange={(e) => setShowDust(e.target.checked)} />
            <span>尘埃代币</span>
          </label>
        </div>
      </div>

      {tokenRows.length === 0 && !loading && (
        <pre className="portfolio-fallback">{summary || '暂无链上数据，请确认已连接钱包并刷新。'}</pre>
      )}

      <div className="portfolio-table-card portfolio-token-table-card">
        <div
          id="portfolio-token-list"
          className={`portfolio-token-scroll${tokensExpanded ? ' is-expanded' : ''}`}
        >
          <table className="portfolio-elsa-table portfolio-token-table">
          <thead>
            <tr>
              <th>代币</th>
              <th>余额</th>
              <th>价值（美元）</th>
              <th>成本均价</th>
              <th>未实现盈亏</th>
              <th>来源</th>
            </tr>
          </thead>
          <tbody>
            {displayedTokenRows.map((row) => {
              const tokenAnalytics = analyticsByMint.get(row.mint || (row.kind === 'native' ? SOL_MINT : ''));
              return <tr key={row.id}>
                <td>
                  <div className="portfolio-token-cell">
                    <TokenAvatar src={row.logo} label={row.symbol} />
                    <div>
                      <div className="portfolio-token-symbol">{row.symbol}</div>
                      <div className="portfolio-token-network">
                        {row.name && row.name.toUpperCase() !== row.symbol.toUpperCase() && (
                          <><span>{row.name}</span><span aria-hidden> · </span></>
                        )}
                        <span>{row.network}</span>
                        {row.mint && (
                          <>
                            <span aria-hidden> · </span>
                            <span className="portfolio-token-mint" title={row.mint}>
                              {shortAddress(row.mint)}
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </td>
                <td className="portfolio-num">{formatAmount(row.amount, row.symbol)}</td>
                <td className="portfolio-num">{row.usd === undefined ? '—' : formatUsd(row.usd)}</td>
                <td className="portfolio-num">
                  {tokenAnalytics?.cost_basis_status === 'not_applicable'
                    ? '—'
                    : tokenAnalytics?.average_cost_usd != null
                      ? formatTokenPrice(tokenAnalytics.average_cost_usd)
                      : '成本未知'}
                </td>
                <td
                  className={`portfolio-num ${
                    (tokenAnalytics?.unrealized_pnl_usd || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'
                  }`}
                  title={tokenAnalytics?.cost_basis_status === 'partial' ? '仅计算已知成本部分' : undefined}
                >
                  {tokenAnalytics?.unrealized_pnl_usd == null
                    ? '—'
                    : `${formatSignedUsd(tokenAnalytics.unrealized_pnl_usd)}${
                        tokenAnalytics.pnl_percent == null
                          ? ''
                          : ` (${tokenAnalytics.pnl_percent > 0 ? '+' : ''}${tokenAnalytics.pnl_percent.toFixed(1)}%)`
                      }`}
                </td>
                <td>
                  <span className={sourceClass(tokenAnalytics?.source)}>
                    {sourceLabel(tokenAnalytics?.source)}
                  </span>
                </td>
              </tr>;
            })}
          </tbody>
          </table>
        </div>
        {tokenRows.length > 0 && (
          <div className="portfolio-token-summary">
            <span>已计价资产总计</span>
            <strong>{formatUsd(tokenTotalUsd)}</strong>
          </div>
        )}
      </div>

      {positionRows.length > 0 && (
        <>
          <div className="portfolio-section-head portfolio-position-head">
            <h3 className="portfolio-section-title">仓位（{positionRows.length}）</h3>
          </div>

          <div className="portfolio-table-card">
            <table className="portfolio-elsa-table">
              <thead>
                <tr>
                  <th>代币</th>
                  <th>数量</th>
                  <th>价值 (USD)</th>
                  <th>APY</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {positionRows.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <div className="portfolio-token-cell">
                        <TokenAvatar label={row.title} />
                        <div>
                          <div className="portfolio-token-symbol">{row.title}</div>
                          <div className="portfolio-token-network">{row.subtitle}</div>
                        </div>
                      </div>
                    </td>
                    <td className="portfolio-num">{row.amount}</td>
                    <td className="portfolio-num">{row.usd === undefined ? '—' : formatUsd(row.usd)}</td>
                    <td className="portfolio-num portfolio-apy">{row.apy ? `${row.apy}%` : '—'}</td>
                    <td>
                      <span className={row.status === 'Active' ? 'position-status position-status-active' : 'position-status'}>
                        {row.status || '—'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            <tfoot>
              <tr>
                <td>Total</td>
                <td />
                <td className="portfolio-num">{formatUsd(positionTotalUsd)}</td>
                <td colSpan={2} />
              </tr>
            </tfoot>
            </table>
          </div>
        </>
      )}

      {summary && tokenRows.length === 0 && loading === false && (
        <pre className="portfolio-fallback">{summary}</pre>
      )}

      <DepositModal
        open={depositOpen}
        address={depositAddress}
        chainLabel="Solana（SOL / SPL）"
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
