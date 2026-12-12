import {
  type WalletActivityRow,
  type WalletSyncStatus
} from '../../api/portfolio';
import {
  type ActivitySourceFilter
} from '../../lib/portfolioActivities';
import { ACTIVITY_TYPE_ICON, ACTIVITY_TYPE_LABEL, activityTypeClass, COLLAPSED_ACTIVITY_ROWS, formatActivityTime, relativeSyncLabel, sourceClass, sourceLabel, syncStatusLabel } from './format';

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
  const canExpand = visibleActivities.length > COLLAPSED_ACTIVITY_ROWS;
  const isInitialLoading = loading && activities.length === 0;
  const hasPersistedRowsToLoad = activities.length < syncedCount;
  const canLoadMore = hasPersistedRowsToLoad || !historyComplete;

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
              : `${syncStatusLabel(syncStatus, syncStatus === 'cached' || syncStatus === 'error')} · ${relativeSyncLabel(asOf)} · 已记录 ${syncedCount || activities.length} 条 · 链上签名核验`}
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
            <span className={loading ? 'portfolio-refresh-icon is-loading' : 'portfolio-refresh-icon'} aria-hidden>↻</span>
            {loading ? '同步中' : error ? '重试' : '刷新'}
          </button>
        </div>
      </div>

      <div
        className="portfolio-activity-card"
        data-activity-count={activities.length}
        data-rendered-count={displayedActivities.length}
      >
        <div className="portfolio-activity-list" role="list" aria-label="最近链上活动">
          {displayedActivities.map((row, index) => {
            const signature = typeof row.signature === 'string' ? row.signature : '';
            const detail = row.detail || (signature ? `${signature.slice(0, 8)}…` : '查看链上交易');
            const rowKey = row.id || signature || `${row.type || 'transaction'}-${row.block_time ?? row.time ?? index}-${index}`;
            const transferParts = detail.split('→').map((part) => part.trim()).filter(Boolean);
            const detailContent = transferParts.length === 2 ? (
              <>
                <span className="portfolio-activity-asset">{transferParts[0]}</span>
                <span className="portfolio-activity-arrow" aria-hidden>→</span>
                <span className="portfolio-activity-asset">{transferParts[1]}</span>
              </>
            ) : <span className="portfolio-activity-asset">{detail}</span>;
            const status = row.status === 'Success' ? '成功' : row.status === 'Failed' ? '失败' : row.status || '未知';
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
                    {row.explorer_url ? (
                      <a href={row.explorer_url} target="_blank" rel="noreferrer" className="portfolio-activity-link">
                        {detailContent}
                        <span className="portfolio-activity-external" aria-hidden>↗</span>
                      </a>
                    ) : detailContent}
                  </div>
                  <div className="portfolio-activity-meta">
                    <span className="portfolio-activity-type">{ACTIVITY_TYPE_LABEL[row.type] || row.type || '交易'}</span>
                    <span aria-hidden>·</span>
                    <span className={sourceClass(row.source)}>{row.source_label || sourceLabel(row.source)}</span>
                  </div>
                </div>
                <div className="portfolio-activity-side">
                  <span className={`portfolio-activity-status ${statusClass}`}>
                    <span className="portfolio-activity-status-dot" aria-hidden />
                    {status}
                  </span>
                  <time className="portfolio-activity-time portfolio-num" dateTime={row.time || undefined}>
                    {formatActivityTime(row.time, row.block_time)}
                  </time>
                </div>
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
        {(canExpand || (!isInitialLoading && canLoad && canLoadMore)) && (
          <div className="portfolio-activity-footer">
            {canExpand && (
              <button
                type="button"
                className="portfolio-activity-more"
                aria-expanded={expanded}
                onClick={onToggleExpanded}
              >
                {expanded ? '收起活动记录' : `查看全部 ${visibleActivities.length} 条`}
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
                  ? '正在同步…'
                  : hasPersistedRowsToLoad
                    ? '加载更多记录'
                    : '同步更早记录'}
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
