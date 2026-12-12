import { usePortfolioController } from '../hooks/usePortfolioController';
import { DepositModal } from './DepositModal';
import { relativeSyncLabel, syncStatusLabel } from './portfolio/format';
import { PortfolioActivitySection } from './portfolio/PortfolioActivitySection';
import { PortfolioOverview } from './portfolio/PortfolioOverview';
import { PortfolioPositions } from './portfolio/PortfolioPositions';
import { PortfolioTokens } from './portfolio/PortfolioTokens';

export function Portfolio() {
  const controller = usePortfolioController();
  const {
    activities,
    activitiesError,
    activitiesExpanded,
    activitiesLoading,
    activityAsOf,
    activitySourceFilter,
    activitySync,
    activitySyncStatus,
    analytics,
    canDeposit,
    canSwap,
    depositAddress,
    depositOpen,
    displayedActivities,
    err,
    errors,
    fromCache,
    goToSwap,
    load,
    loadActivities,
    loading,
    portfolioSyncStatus,
    setActivitiesExpanded,
    setActivitySourceFilter,
    setDepositOpen,
    summary,
    syncedAt,
    tokenRows,
    userId,
    visibleActivities,
    visibleAddress,
  } = controller;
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
            {` · ${syncStatusLabel(portfolioSyncStatus, fromCache)}`}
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
            title={canSwap ? '去对话设置兑换' : '仅 Solana 钱包可用'}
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

      <PortfolioOverview controller={controller} />

      <PortfolioTokens controller={controller} />

      <PortfolioPositions controller={controller} />

      <PortfolioActivitySection
        activities={activities}
        visibleActivities={visibleActivities}
        displayedActivities={displayedActivities}
        sourceFilter={activitySourceFilter}
        expanded={activitiesExpanded}
        loading={activitiesLoading}
        error={activitiesError}
        syncStatus={activitySyncStatus}
        asOf={activityAsOf}
        canLoad={canSwap}
        syncedCount={activitySync?.synced_count || analytics?.coverage?.synced_count || activities.length}
        historyComplete={activitySync?.history_complete || analytics?.history_complete || false}
        onFilterChange={(filter) => {
          setActivitySourceFilter(filter);
          setActivitiesExpanded(false);
        }}
        onToggleExpanded={() => setActivitiesExpanded((value) => !value)}
        onRefresh={() => loadActivities()}
        onBackfill={() => loadActivities({
          loadMore: true,
          backfill: activities.length >= (
            activitySync?.synced_count || analytics?.coverage?.synced_count || activities.length
          ),
        })}
      />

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
