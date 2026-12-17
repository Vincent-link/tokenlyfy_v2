import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import type { DiscoveryCandidate } from '../api/swap';
import { AssetCompareTray } from '../components/discovery/AssetCompareTray';
import { AssetDetailDrawer } from '../components/discovery/AssetDetailDrawer';
import { DiscoveryCandidateCard } from '../components/discovery/DiscoveryCandidateCard';
import { type CompareCandidateItem } from '../components/discovery/DiscoveryTokenIcon';
import {
  DiscoveryQueryError,
  useAssetDiscoveryQuery,
  useTokenSearchQuery,
  type DiscoveryCategory,
} from '../hooks/queries/useAssetDiscoveryQuery';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';
import {
  filterAndSortCandidates,
  type DiscoveryInterval,
  type DiscoverySortBy,
} from '../lib/discoveryMetrics';
import { getDiscoveryCompareAction } from '../lib/discoveryQuote';
import { DISCOVERY_BROWSER_TIMEOUT_MS, friendlyDiscoveryError } from '../lib/discoveryRequestPolicy';

type Category = DiscoveryCategory;

const CATEGORIES: { id: Category; labelZh: string; labelEn: string }[] = [
  { id: 'toporganicscore', labelZh: '自然活跃', labelEn: 'Top Organic' },
  { id: 'toptraded', labelZh: '交易活跃', labelEn: 'Most Traded' },
  { id: 'toptrending', labelZh: '趋势上升', labelEn: 'Trending' },
];

const INTERVALS: DiscoveryInterval[] = ['5m', '1h', '6h', '24h'];

export function AssetDiscoveryPage() {
  const { locale, pick } = useI18n();
  const numberLocale = formatNumberLocale(locale);
  const [category, setCategory] = useState<Category>('toporganicscore');
  const [interval, setInterval] = useState<DiscoveryInterval>('1h');
  const [hideStablecoins, setHideStablecoins] = useState(true);
  const [sortBy, setSortBy] = useState<DiscoverySortBy>('default');
  const [searchInput, setSearchInput] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [selected, setSelected] = useState<DiscoveryCandidate | null>(null);
  const [compareList, setCompareList] = useState<CompareCandidateItem[]>([]);
  const [copiedMint, setCopiedMint] = useState<string | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (!trimmed) {
      setDebouncedQuery('');
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(trimmed);
    }, 350);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const isSearchMode = debouncedQuery.trim().length > 0;
  const discoveryQuery = useAssetDiscoveryQuery(category, interval, 16, locale);
  const searchQuery = useTokenSearchQuery(debouncedQuery, 12, locale);

  const rawItems = useMemo(
    () => (isSearchMode ? (searchQuery.data ?? []) : (discoveryQuery.data?.candidates ?? [])),
    [isSearchMode, searchQuery.data, discoveryQuery.data],
  );
  const items = useMemo(
    () =>
      filterAndSortCandidates(rawItems, {
        hideStablecoins: isSearchMode ? false : hideStablecoins,
        sortBy,
      }),
    [rawItems, isSearchMode, hideStablecoins, sortBy],
  );
  const hiddenStablecoinCount =
    !isSearchMode && hideStablecoins ? Math.max(0, rawItems.length - items.length) : 0;

  const activeQuery = isSearchMode ? searchQuery : discoveryQuery;
  const loading = activeQuery.isLoading || activeQuery.isFetching;
  const error = activeQuery.error
    ? activeQuery.error instanceof DiscoveryQueryError
      ? friendlyDiscoveryError(activeQuery.error.rawCause, activeQuery.error.didTimeout, locale)
      : friendlyDiscoveryError(activeQuery.error, false, locale)
    : null;
  const feedMeta = !isSearchMode ? discoveryQuery.data : undefined;
  const feedCachedAt = feedMeta?.cachedAt ?? null;
  const activeUpdatedAt = activeQuery.dataUpdatedAt;

  const loadedAt = useMemo(() => {
    if (feedCachedAt) {
      const parsed = new Date(feedCachedAt);
      if (Number.isFinite(parsed.getTime())) return parsed;
    }
    return activeUpdatedAt > 0 ? new Date(activeUpdatedAt) : null;
  }, [feedCachedAt, activeUpdatedAt]);

  const compareAction =
    compareList.length === 2
      ? getDiscoveryCompareAction(compareList[0], compareList[1], locale)
      : null;

  const toggleCompare = (token: CompareCandidateItem) => {
    setCompareList((prev) => {
      if (prev.some((item) => item.mint === token.mint)) {
        return prev.filter((item) => item.mint !== token.mint);
      }
      if (prev.length >= 2) return prev;
      return [
        ...prev,
        {
          symbol: token.symbol,
          name: token.name,
          mint: token.mint,
          logo_uri: token.logo_uri,
        },
      ];
    });
  };

  useEffect(() => {
    setSelected(null);
  }, [category, interval, debouncedQuery]);

  useEffect(() => {
    setCopiedMint(null);
    if (!selected) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSelected(null);
    };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [selected]);

  useEffect(
    () => () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    },
    [],
  );

  const handleSearchSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setDebouncedQuery(searchInput.trim());
  };

  const clearSearch = () => {
    setSearchInput('');
    setDebouncedQuery('');
  };

  const copyMint = async (mint: string) => {
    try {
      await navigator.clipboard.writeText(mint);
      setCopiedMint(mint);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => {
        setCopiedMint(null);
        copyTimerRef.current = null;
      }, 1800);
    } catch {
      /* ignore */
    }
  };

  const selectedInCompare = selected
    ? compareList.some((item) => item.mint === selected.token.mint)
    : false;
  const selectedCompareDisabled = !selectedInCompare && compareList.length >= 2;

  return (
    <section className={`asset-discovery-page${compareList.length > 0 ? ' has-compare-tray' : ''}`}>
      <div className="asset-discovery-head">
        <div>
          <span className="login-brand-tag">
            {pick('SOLANA · 资产情报', 'SOLANA · ASSET INTELLIGENCE')}
          </span>
          <h1>{pick('候选资产发现', 'Solana Asset Discovery')}</h1>
          <p>
            {pick(
              '基于 Jupiter Tokens V2 实时盘口与确定性链上体检筛选；支持按符号或 Mint 地址检索任意 Solana 代币，Agent 只负责解释，不会代为买入。',
              'Screened with live Jupiter Tokens V2 metrics and deterministic on-chain checks. Search any Solana token by symbol or mint; the assistant explains only and never auto-buys.',
            )}
          </p>
        </div>
        <Link className="btn-primary-sm" to="/chat">
          {pick('问交易助手', 'Ask Assistant')}
        </Link>
      </div>

      <form className="asset-discovery-search-row" onSubmit={handleSearchSubmit}>
        <div className="asset-discovery-search-box">
          <span className="asset-search-icon" aria-hidden="true">
            ⌕
          </span>
          <input
            type="search"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder={pick(
              '搜索代币符号、名称或粘贴 Mint 地址（如 BONK、JUP）',
              'Search symbol, name, or paste Solana mint (e.g. BONK, JUP)',
            )}
            aria-label={pick('搜索 Solana 代币', 'Search Solana tokens')}
          />
          {searchInput && (
            <button
              type="button"
              className="asset-search-clear"
              onClick={clearSearch}
              aria-label={pick('清空搜索', 'Clear search')}
            >
              ×
            </button>
          )}
        </div>
        <button type="submit" className="asset-search-submit">
          {pick('搜索', 'Search')}
        </button>
        {isSearchMode && (
          <div className="asset-search-status">
            <span>
              {pick(
                `“${debouncedQuery}” · ${items.length} 个结果`,
                `"${debouncedQuery}" · ${items.length} results`,
              )}
            </span>
            <button type="button" onClick={clearSearch}>
              {pick('返回榜单', 'Back to feed')}
            </button>
          </div>
        )}
      </form>

      <div className="asset-discovery-toolbar">
        <div
          className="asset-discovery-tabs"
          role="tablist"
          aria-label={pick('候选资产类型', 'Candidate categories')}
        >
          {CATEGORIES.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={!isSearchMode && category === item.id}
              className={!isSearchMode && category === item.id ? 'active' : ''}
              onClick={() => {
                clearSearch();
                setCategory(item.id);
              }}
            >
              {pick(item.labelZh, item.labelEn)}
            </button>
          ))}
        </div>

        <div className="asset-discovery-controls">
          {!isSearchMode && (
            <div
              className="asset-discovery-intervals"
              role="group"
              aria-label={pick('榜单时间窗口', 'Ranking window')}
            >
              {INTERVALS.map((win) => (
                <button
                  key={win}
                  type="button"
                  className={interval === win ? 'active' : ''}
                  onClick={() => setInterval(win)}
                >
                  {win}
                </button>
              ))}
            </div>
          )}

          {!isSearchMode && (
            <button
              type="button"
              className={hideStablecoins ? 'asset-filter-toggle active' : 'asset-filter-toggle'}
              aria-pressed={hideStablecoins}
              onClick={() => setHideStablecoins((prev) => !prev)}
            >
              {pick('隐藏稳定币', 'Hide Stablecoins')}
              {hiddenStablecoinCount > 0 ? ` (${hiddenStablecoinCount})` : ''}
            </button>
          )}

          <select
            className="asset-sort-select"
            aria-label={pick('排序方式', 'Sort candidates')}
            value={sortBy}
            onChange={(event) => setSortBy(event.target.value as DiscoverySortBy)}
          >
            <option value="default">{pick('默认排序', 'Default Order')}</option>
            <option value="priceChange24h">{pick('24h 涨幅优先', '24h Change')}</option>
            <option value="volume24h">{pick('24h 成交量优先', '24h Volume')}</option>
            <option value="liquidity">{pick('流动性优先', 'Liquidity')}</option>
            <option value="riskScore">{pick('检查分优先', 'Tech Score')}</option>
          </select>

          <button
            type="button"
            className="asset-refresh-btn"
            onClick={() => void activeQuery.refetch()}
            disabled={loading}
            title={pick('刷新数据', 'Refresh feed')}
            aria-label={pick('刷新数据', 'Refresh feed')}
          >
            ↻
          </button>
        </div>
      </div>

      <p className="asset-discovery-disclaimer">
        {isSearchMode
          ? pick(
              '搜索结果会包含未认证或低流动性代币，交易前请重点核对增发/冻结权限与池子深度。',
              'Search results include unverified or lower-liquidity tokens — review authorities and depth carefully before swapping.',
            )
          : pick(
              '技术检查分只反映当前可检测的权限、流动性与链上数据完整度，不代表投资质量或上涨概率。',
              'Technical scores reflect detectable authorities, liquidity, and on-chain completeness only — not investment advice or return forecasts.',
            )}
        {loadedAt
          ? pick(
              ` 数据更新于 ${loadedAt.toLocaleTimeString(numberLocale, { hour: '2-digit', minute: '2-digit' })}。`,
              ` Updated at ${loadedAt.toLocaleTimeString(numberLocale, { hour: '2-digit', minute: '2-digit' })}.`,
            )
          : ''}
      </p>

      {!isSearchMode && feedMeta?.stale && (
        <div className="asset-stale-banner" role="status">
          <span>
            {pick(
              '上游行情接口暂时繁忙，当前展示近期服务端缓存快照。',
              'Upstream discovery feed is temporarily busy; showing a recent cached snapshot.',
            )}
          </span>
          <button type="button" onClick={() => void discoveryQuery.refetch()}>
            {pick('重新获取实时数据', 'Refresh live')}
          </button>
        </div>
      )}

      {loading && (
        <div className="asset-discovery-status" role="status" aria-live="polite">
          <span className="asset-discovery-spinner" aria-hidden="true" />
          <strong>
            {isSearchMode
              ? pick(`正在搜索 "${debouncedQuery}"`, `Searching "${debouncedQuery}"`)
              : pick('正在获取 Jupiter 候选数据', 'Fetching Jupiter candidates')}
          </strong>
          <small>
            {pick(
              `最长等待 ${DISCOVERY_BROWSER_TIMEOUT_MS / 1000} 秒，可随时切换筛选条件`,
              `Waits up to ${DISCOVERY_BROWSER_TIMEOUT_MS / 1000}s; you can switch filters anytime`,
            )}
          </small>
        </div>
      )}

      {!loading && error && (
        <div className="asset-discovery-status is-error" role="alert">
          <strong>
            {isSearchMode
              ? pick('代币搜索暂时失败', 'Token search failed')
              : pick('暂时无法加载候选资产', 'Unable to load candidate tokens')}
          </strong>
          <p>{error}</p>
          <button type="button" onClick={() => void activeQuery.refetch()}>
            {pick('重新加载', 'Retry')}
          </button>
        </div>
      )}

      {!loading && !error && items.length === 0 && (
        <div className="asset-discovery-status">
          <strong>
            {isSearchMode
              ? pick(`未找到与 "${debouncedQuery}" 匹配的 Solana 代币`, `No Solana tokens matched "${debouncedQuery}"`)
              : pick('当前没有符合条件的候选资产', 'No matching candidate tokens')}
          </strong>
          <small>
            {isSearchMode
              ? pick('请检查代币符号或 Mint 合约地址后重试。', 'Check the symbol or Solana mint address and try again.')
              : hiddenStablecoinCount > 0
                ? pick('当前结果均为稳定币，关闭“隐藏稳定币”即可查看。', 'All matching results are stablecoins — turn off "Hide Stablecoins" to view them.')
                : pick('可以切换其他筛选条件或时间窗口后重新查看。', 'Try switching to another category or time window.')}
          </small>
        </div>
      )}

      <div className="asset-discovery-grid">
        {items.map((candidate) => {
          const isInCompare = compareList.some((item) => item.mint === candidate.token.mint);
          return (
            <DiscoveryCandidateCard
              key={candidate.token.mint}
              candidate={candidate}
              isInCompare={isInCompare}
              compareDisabled={!isInCompare && compareList.length >= 2}
              copiedMint={copiedMint}
              onSelect={setSelected}
              onToggleCompare={toggleCompare}
              onCopyMint={copyMint}
            />
          );
        })}
      </div>

      {selected && (
        <AssetDetailDrawer
          selected={selected}
          isInCompare={selectedInCompare}
          compareDisabled={selectedCompareDisabled}
          copiedMint={copiedMint}
          onClose={() => setSelected(null)}
          onToggleCompare={toggleCompare}
          onCopyMint={copyMint}
        />
      )}

      {compareList.length > 0 && (
        <AssetCompareTray
          compareList={compareList}
          compareAction={compareAction}
          onRemove={(mint) => setCompareList((prev) => prev.filter((row) => row.mint !== mint))}
          onClear={() => setCompareList([])}
        />
      )}
    </section>
  );
}
