import { usePortfolioController } from '../hooks/usePortfolioController';
import { useI18n } from '../i18n/I18nContext';
import { DepositModal } from './DepositModal';
import { relativeSyncLabel, syncStatusLabel } from './portfolio/format';
import { PortfolioActivitySection } from './portfolio/PortfolioActivitySection';
import { PortfolioOverview } from './portfolio/PortfolioOverview';
import { PortfolioPositions } from './portfolio/PortfolioPositions';
import { PortfolioTokens } from './portfolio/PortfolioTokens';

export function Portfolio() {
  const { locale, pick } = useI18n();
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
        <p>{pick('请先连接钱包并同步，以查看资产组合。', 'Connect your wallet and sync to view your portfolio.')}</p>
        <p className="subtle">
          {pick(
            '请安装 Phantom 或 Backpack，并点击右上角登录。',
            'Install Phantom or Backpack and click Sign in at the top right.',
          )}
        </p>
      </div>
    );
  }

  return (
    <div className="panel portfolio-page portfolio-elsa dark-panel">
      <div className="portfolio-page-head">
        <div>
          <h2 className="panel-title portfolio-title">{pick('投资组合', 'Portfolio')}</h2>
          <p className="portfolio-sync-line">
            {loading
              ? pick('正在同步链上资产...', 'Syncing on-chain assets...')
              : relativeSyncLabel(syncedAt, locale)}
            {` · ${syncStatusLabel(portfolioSyncStatus, fromCache, locale)}`}
          </p>
        </div>
        <div className="portfolio-head-actions">
          <span className="portfolio-address-pill" title={depositAddress || undefined}>
            {visibleAddress}
          </span>
          <button
            type="button"
            className="portfolio-icon-btn"
            title={pick('后台同步', 'Sync in background')}
            disabled={loading}
            onClick={() => load(true)}
          >
            {loading ? pick('同步中', 'Syncing') : '↻'}
          </button>
          <button type="button" className="portfolio-icon-btn" disabled={!canDeposit} onClick={() => setDepositOpen(true)}>
            {pick('充值', 'Deposit')}
          </button>
          <button
            type="button"
            className="portfolio-icon-btn portfolio-swap-btn"
            disabled={!canSwap}
            title={canSwap ? pick('去对话设置兑换', 'Open Chat to prepare a swap') : pick('仅 Solana 钱包可用', 'Solana wallets only')}
            onClick={goToSwap}
          >
            {pick('兑换', 'Swap')}
          </button>
        </div>
      </div>
      {err && <p className="error-text">{err}</p>}
      {errors.length > 0 && (
        <div className="warn-box dark-warn">
          <strong>{pick('提示：', 'Note: ')}</strong>
          {errors.join(pick('；', '; '))}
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
        chainLabel={pick('Solana（SOL / SPL）', 'Solana (SOL / SPL)')}
        onClose={() => setDepositOpen(false)}
      />
    </div>
  );
}
