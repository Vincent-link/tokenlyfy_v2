import {
  type WalletActivityRow,
  type WalletSyncStatus,
} from '../../api/portfolio';
import { useI18n } from '../../i18n/I18nContext';
import { type ActivitySourceFilter } from '../../lib/portfolioActivities';
import { isSafeExternalUrl } from '../../lib/safeExternalUrl';
import {
  ACTIVITY_TYPE_ICON,
  activityTypeClass,
  activityTypeLabel,
  COLLAPSED_ACTIVITY_ROWS,
  formatActivityTime,
  relativeSyncLabel,
  sourceClass,
  sourceLabel,
  syncStatusLabel,
} from './format';

export interface PortfolioActivitySectionProps {
  activities: WalletActivityRow[];
  visibleActivities: WalletActivityRow[];
  displayedActivities: WalletActivityRow[];
  sourceFilter: ActivitySourceFilter;
  expanded: boolean;
  loading: boolean;
  error: string | null;
  syncStatus: WalletSyncStatus;
  asOf: string | null;
  canLoad: boolean;
  syncedCount: number;
  historyComplete: boolean;
  onFilterChange: (filter: ActivitySourceFilter) => void;
  onToggleExpanded: () => void;
  onRefresh: () => void;
  onBackfill: () => void;
}

export function PortfolioActivitySection({
  activities,
  visibleActivities,
  displayedActivities,
  sourceFilter,
  expanded,
  loading,
  error,
  syncStatus,
  asOf,
  canLoad,
  syncedCount,
  historyComplete,
  onFilterChange,
  onToggleExpanded,
  onRefresh,
  onBackfill,
}: PortfolioActivitySectionProps) {
  const { locale, pick } = useI18n();
  const canExpand = visibleActivities.length > COLLAPSED_ACTIVITY_ROWS;
  const isInitialLoading = loading && activities.length === 0;
  const hasPersistedRowsToLoad = activities.length < syncedCount;
  const canLoadMore = hasPersistedRowsToLoad || !historyComplete;

  return (
    <section id="portfolio-activity-section" className="portfolio-activity-section" aria-labelledby="portfolio-activity-title">
      <div className="portfolio-section-head portfolio-position-head">
        <div>
          <h3 id="portfolio-activity-title" className="portfolio-section-title">
            {pick('最近活动', 'Recent Activity')}
            {isInitialLoading
              ? ''
              : pick(`（${visibleActivities.length}）`, ` (${visibleActivities.length})`)}
          </h3>
          <p className="portfolio-section-note">
            {isInitialLoading
              ? pick('正在同步链上记录…', 'Syncing on-chain records…')
              : pick(
                  `${syncStatusLabel(syncStatus, syncStatus === 'cached' || syncStatus === 'error', locale)} · ${relativeSyncLabel(asOf, locale)} · 已记录 ${syncedCount || activities.length} 条 · 链上签名核验`,
                  `${syncStatusLabel(syncStatus, syncStatus === 'cached' || syncStatus === 'error', locale)} · ${relativeSyncLabel(asOf, locale)} · ${syncedCount || activities.length} recorded · Verified on-chain`,
                )}
          </p>
        </div>
        <div className="portfolio-activity-actions">
          <div className="portfolio-source-filter" role="group" aria-label={pick('交易来源筛选', 'Filter by activity source')}>
            <button type="button" className={sourceFilter === 'all' ? 'active' : ''} onClick={() => onFilterChange('all')}>
              {pick('全部', 'All')}
            </button>
            <button type="button" className={sourceFilter === 'noa' ? 'active' : ''} onClick={() => onFilterChange('noa')}>
              {pick('Noa 辅助', 'Noa Assisted')}
            </button>
            <button type="button" className={sourceFilter === 'external' ? 'active' : ''} onClick={() => onFilterChange('external')}>
              {pick('外部操作', 'External')}
            </button>
          </div>
          <button
            type="button"
            className="portfolio-refresh-btn"
            disabled={loading}
            onClick={onRefresh}
          >
            <span className={loading ? 'portfolio-refresh-icon is-loading' : 'portfolio-refresh-icon'} aria-hidden>↻</span>
            {loading ? pick('同步中', 'Syncing') : error ? pick('重试', 'Retry') : pick('刷新', 'Refresh')}
          </button>
        </div>
      </div>

      <div
        className="portfolio-activity-card"
        data-activity-count={activities.length}
        data-rendered-count={displayedActivities.length}
      >
        <div className="portfolio-activity-list" role="list" aria-label={pick('最近链上活动', 'Recent on-chain activity')}>
          {displayedActivities.map((row, index) => {
            const signature = typeof row.signature === 'string' ? row.signature : '';
            const detail = row.detail || (signature ? `${signature.slice(0, 8)}…` : pick('查看链上交易', 'View transaction'));
            const rowKey = row.id || signature || `${row.type || 'transaction'}-${row.block_time ?? row.time ?? index}-${index}`;
            const transferParts = detail.split('→').map((part) => part.trim()).filter(Boolean);
            const detailContent = transferParts.length === 2 ? (
              <>
                <span className="portfolio-activity-asset">{transferParts[0]}</span>
                <span className="portfolio-activity-arrow" aria-hidden>→</span>
                <span className="portfolio-activity-asset">{transferParts[1]}</span>
              </>
            ) : <span className="portfolio-activity-asset">{detail}</span>;
            const status =
              row.status === 'Success'
                ? pick('成功', 'Success')
                : row.status === 'Failed'
                  ? pick('失败', 'Failed')
                  : row.status || pick('未知', 'Unknown');
            const statusClass = row.status === 'Success'
              ? 'is-success'
              : row.status === 'Failed'
                ? 'is-failed'
                : 'is-pending';
            return (
              <article className="portfolio-activity-list-row" role="listitem" key={rowKey}>
                <span className={`portfolio-activity-icon type-${activityTypeClass(row.type)}`} aria-hidden>
                  {ACTIVITY_TYPE_ICON[row.type] || ACTIVITY_TYPE_ICON.Transaction}
                </span>
                <div className="portfolio-activity-main">
                  <div className="portfolio-activity-detail">
                    {(() => {
                      const safeExplorerUrl = isSafeExternalUrl(row.explorer_url, { requireHttps: true });
                      return safeExplorerUrl ? (
                        <a href={safeExplorerUrl} target="_blank" rel="noopener noreferrer" className="portfolio-activity-link">
                          {detailContent}
                          <span className="portfolio-activity-external" aria-hidden>↗</span>
                        </a>
                      ) : detailContent;
                    })()}
                  </div>
                  <div className="portfolio-activity-meta">
                    <span className="portfolio-activity-type">{activityTypeLabel(row.type, locale)}</span>
                    <span aria-hidden>·</span>
                    <span className={sourceClass(row.source)}>
                      {locale === 'en' ? sourceLabel(row.source, locale) : row.source_label || sourceLabel(row.source, locale)}
                    </span>
                  </div>
                </div>
                <div className="portfolio-activity-side">
                  <span className={`portfolio-activity-status ${statusClass}`}>
                    <span className="portfolio-activity-status-dot" aria-hidden />
                    {status}
                  </span>
                  <time className="portfolio-activity-time portfolio-num" dateTime={row.time || undefined}>
                    {formatActivityTime(row.time, row.block_time, locale)}
                  </time>
                </div>
              </article>
            );
          })}
        </div>

        {isInitialLoading && (
          <div className="portfolio-empty-row">{pick('正在拉取链上活动…', 'Loading on-chain activity…')}</div>
        )}
        {!isInitialLoading && activities.length === 0 && (
          <div className="portfolio-empty-row">
            {error
              ? pick(`活动加载失败：${error}`, `Failed to load activity: ${error}`)
              : canLoad
                ? pick(
                    '暂无近期链上活动。完成兑换后可在此查看 Swap 记录。',
                    'No recent on-chain activity yet. Completed swaps will appear here.',
                  )
                : pick('仅 Solana 钱包可查看链上活动。', 'On-chain activity is available for Solana wallets only.')}
          </div>
        )}
        {!isInitialLoading && activities.length > 0 && displayedActivities.length === 0 && (
          <div className="portfolio-empty-row">
            {visibleActivities.length === 0
              ? pick('当前筛选条件下没有交易。', 'No transactions match this filter.')
              : pick(
                  `已获取 ${visibleActivities.length} 条活动，但列表生成异常，请点击刷新。`,
                  `Loaded ${visibleActivities.length} items, but the list failed to render — click Refresh.`,
                )}
          </div>
        )}
        {!isInitialLoading && activities.length > 0 && error && (
          <div className="portfolio-inline-warning" role="status">
            {pick(
              `上次同步失败：${error}。当前显示最近一次成功结果。`,
              `Last sync failed: ${error}. Showing most recent successful data.`,
            )}
          </div>
        )}
        {(canExpand || (!isInitialLoading && canLoad && canLoadMore)) && (
          <div className="portfolio-activity-footer">
            {canExpand && (
              <button
                type="button"
                className="portfolio-activity-more"
                aria-expanded={expanded}
                onClick={onToggleExpanded}
              >
                {expanded
                  ? pick('收起活动记录', 'Collapse Activity')
                  : pick(`查看全部 ${visibleActivities.length} 条`, `Show All (${visibleActivities.length})`)}
                <span aria-hidden>{expanded ? '↑' : '↓'}</span>
              </button>
            )}
            {!isInitialLoading && canLoad && canLoadMore && (
              <button
                type="button"
                className="portfolio-activity-backfill"
                disabled={loading}
                onClick={onBackfill}
              >
                {loading
                  ? pick('正在同步…', 'Syncing…')
                  : hasPersistedRowsToLoad
                    ? pick('加载更多记录', 'Load More')
                    : pick('同步更早记录', 'Sync Older History')}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
