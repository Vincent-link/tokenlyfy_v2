import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ALERTS_CHANGED_EVENT,
  enablePriceAlertPush,
  type AlertNotification,
  type PriceAlert,
  type PriceAlertStatus,
} from '../api/alerts';
import {
  useAlertNotificationsQuery,
  useCancelPriceAlertMutation,
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
  usePriceAlertsQuery,
  useUpdatePriceAlertMutation,
} from '../hooks/queries/usePriceAlertsQuery';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';

function formatPrice(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const maximumFractionDigits = value >= 1 ? 4 : value >= 0.01 ? 6 : 10;
  return `$${value.toLocaleString(undefined, { maximumFractionDigits })}`;
}

export function AlertsPage() {
  const { locale, pick } = useI18n();
  const numberLocale = formatNumberLocale(locale);
  const navigate = useNavigate();
  const [busyId, setBusyId] = useState('');
  const [feedback, setFeedback] = useState('');

  const statusLabel: Record<PriceAlertStatus, string> = {
    active: pick('监控中', 'Active'),
    paused: pick('已暂停', 'Paused'),
    triggered: pick('已触发', 'Triggered'),
    cancelled: pick('已取消', 'Cancelled'),
    expired: pick('已过期', 'Expired'),
  };

  const formatTime = (value?: string | null): string => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString(numberLocale);
  };

  const alertsQuery = usePriceAlertsQuery(true);
  const notificationsQuery = useAlertNotificationsQuery(true);
  const refetchAlerts = alertsQuery.refetch;
  const refetchNotifications = notificationsQuery.refetch;

  useEffect(() => {
    const handleChanged = () => {
      void refetchAlerts();
      void refetchNotifications();
    };
    window.addEventListener(ALERTS_CHANGED_EVENT, handleChanged);
    return () => {
      window.removeEventListener(ALERTS_CHANGED_EVENT, handleChanged);
    };
  }, [refetchAlerts, refetchNotifications]);
  const updateMutation = useUpdatePriceAlertMutation();
  const cancelMutation = useCancelPriceAlertMutation();
  const markReadMutation = useMarkNotificationReadMutation();
  const markAllReadMutation = useMarkAllNotificationsReadMutation();

  const alerts = useMemo(() => alertsQuery.data ?? [], [alertsQuery.data]);
  const notifications = useMemo(() => notificationsQuery.data ?? [], [notificationsQuery.data]);
  const loading = alertsQuery.isLoading || notificationsQuery.isLoading;
  const error = alertsQuery.error instanceof Error
    ? alertsQuery.error.message
    : notificationsQuery.error instanceof Error
      ? notificationsQuery.error.message
      : '';

  const counts = useMemo(() => ({
    active: alerts.filter((item) => item.status === 'active').length,
    paused: alerts.filter((item) => item.status === 'paused').length,
    triggered: alerts.filter((item) => item.status === 'triggered').length,
    unread: notifications.filter((item) => !item.read_at).length,
  }), [alerts, notifications]);

  const changeStatus = async (alert: PriceAlert, status: 'active' | 'paused') => {
    setBusyId(alert.id);
    setFeedback('');
    try {
      await updateMutation.mutateAsync({ alertId: alert.id, status });
      setFeedback(
        status === 'active'
          ? pick(`${alert.symbol} 提醒已恢复。`, `${alert.symbol} alert resumed.`)
          : pick(`${alert.symbol} 提醒已暂停。`, `${alert.symbol} alert paused.`),
      );
    } catch (reason) {
      setFeedback(reason instanceof Error ? reason.message : pick('更新失败', 'Update failed'));
    } finally {
      setBusyId('');
    }
  };

  const cancel = async (alert: PriceAlert) => {
    setBusyId(alert.id);
    setFeedback('');
    try {
      await cancelMutation.mutateAsync(alert.id);
      setFeedback(pick(`${alert.symbol} 提醒已取消。`, `${alert.symbol} alert cancelled.`));
    } catch (reason) {
      setFeedback(reason instanceof Error ? reason.message : pick('取消失败', 'Cancel failed'));
    } finally {
      setBusyId('');
    }
  };

  const readNotification = async (item: AlertNotification) => {
    if (!item.read_at) {
      await markReadMutation.mutateAsync(item.id).catch(() => undefined);
    }
  };

  const readAll = async () => {
    await markAllReadMutation.mutateAsync().catch(() => undefined);
  };

  return (
    <section className="alerts-page">
      <header className="alerts-page-head">
        <div>
          <span className="login-brand-tag">
            {pick('SOLANA · 价格监控', 'SOLANA · PRICE MONITOR')}
          </span>
          <h1>{pick('价格提醒', 'Price Alerts')}</h1>
          <p>
            {pick(
              '价格达到你设定的阈值后发送站内通知。提醒不会自动交易，也不会请求钱包签名。',
              'Receive in-app notifications when target prices are reached. Alerts never execute trades or request wallet signatures.',
            )}
          </p>
        </div>
        <button type="button" className="btn-primary-sm" onClick={() => navigate('/chat')}>
          {pick('创建新提醒', 'Create Alert')}
        </button>
      </header>

      <div className="alerts-summary" aria-label={pick('提醒概览', 'Alert summary')}>
        <div><strong>{counts.active}</strong><span>{pick('监控中', 'Active')}</span></div>
        <div><strong>{counts.paused}</strong><span>{pick('已暂停', 'Paused')}</span></div>
        <div><strong>{counts.triggered}</strong><span>{pick('已触发', 'Triggered')}</span></div>
        <div><strong>{counts.unread}</strong><span>{pick('未读通知', 'Unread')}</span></div>
      </div>

      <div className="alerts-guidance">
        <div>
          <strong>{pick('用自然语言制定策略', 'Set Alerts in Natural Language')}</strong>
          <span>
            {pick(
              '在聊天中输入，例如“CATE 跌到 $0.005 时提醒我”，核对条件后点击启用。',
              'Tell Noa in chat, e.g. "Alert me when SOL drops below $120", review the rule, and enable it.',
            )}
          </span>
        </div>
        <button
          type="button"
          onClick={() =>
            void enablePriceAlertPush()
              .then(() =>
                setFeedback(pick('浏览器后台通知已开启。', 'Browser push notifications enabled.')),
              )
              .catch((reason) => setFeedback(reason instanceof Error ? reason.message : String(reason)))
          }
        >
          {pick('可选：开启后台通知', 'Optional: Enable Push')}
        </button>
      </div>

      {feedback && <p className="alerts-feedback" role="status">{feedback}</p>}
      {error && <p className="wallet-connect-error">{error}</p>}
      {loading ? (
        <div className="auth-loading">{pick('正在加载价格提醒…', 'Loading price alerts…')}</div>
      ) : (
        <div className="alerts-layout">
          <section className="alerts-card" aria-labelledby="alerts-strategies-title">
            <header>
              <h2 id="alerts-strategies-title">{pick('我的策略', 'My Alerts')}</h2>
              <span>{pick(`${alerts.length} 条`, `${alerts.length} total`)}</span>
            </header>
            <div className="alerts-strategy-list">
              {alerts.length === 0 ? (
                <div className="alerts-empty">
                  <strong>{pick('还没有价格提醒', 'No price alerts yet')}</strong>
                  <span>
                    {pick(
                      '去聊天中告诉 Noa 代币、方向和目标价格即可。',
                      'Tell Noa a token, direction, and target price in Chat to create one.',
                    )}
                  </span>
                </div>
              ) : (
                alerts.map((alert) => (
                  <article className="alerts-strategy" key={alert.id}>
                    <div className="alerts-strategy-main">
                      <div>
                        <strong>{alert.symbol}</strong>
                        <span className={`alerts-status status-${alert.status}`}>
                          {statusLabel[alert.status]}
                        </span>
                      </div>
                      <p>
                        {alert.direction === 'below'
                          ? pick('跌到或低于', 'At or below')
                          : pick('涨到或高于', 'At or above')}{' '}
                        <b>{formatPrice(alert.threshold_usd)}</b>
                      </p>
                    </div>
                    <dl>
                      <div><dt>{pick('最近价格', 'Last Price')}</dt><dd>{formatPrice(alert.last_price_usd)}</dd></div>
                      <div><dt>{pick('创建时间', 'Created')}</dt><dd>{formatTime(alert.created_at)}</dd></div>
                      <div>
                        <dt>
                          {alert.status === 'triggered'
                            ? pick('触发时间', 'Triggered')
                            : pick('有效期至', 'Expires')}
                        </dt>
                        <dd>{formatTime(alert.triggered_at || alert.expires_at)}</dd>
                      </div>
                      <div><dt>Mint</dt><dd title={alert.mint}>{alert.mint.slice(0, 6)}…{alert.mint.slice(-6)}</dd></div>
                    </dl>
                    {(alert.status === 'active' || alert.status === 'paused') && (
                      <div className="alerts-strategy-actions">
                        <button
                          type="button"
                          disabled={busyId === alert.id}
                          onClick={() => void changeStatus(alert, alert.status === 'active' ? 'paused' : 'active')}
                        >
                          {alert.status === 'active' ? pick('暂停', 'Pause') : pick('恢复', 'Resume')}
                        </button>
                        <button type="button" disabled={busyId === alert.id} onClick={() => void cancel(alert)}>
                          {pick('取消', 'Cancel')}
                        </button>
                      </div>
                    )}
                  </article>
                ))
              )}
            </div>
          </section>

          <section className="alerts-card alerts-notifications" aria-labelledby="alerts-notifications-title">
            <header>
              <h2 id="alerts-notifications-title">{pick('站内通知', 'Notifications')}</h2>
              {counts.unread > 0 && (
                <button type="button" onClick={() => void readAll()}>
                  {pick('全部已读', 'Mark all read')}
                </button>
              )}
            </header>
            <div className="alerts-notification-list">
              {notifications.length === 0 ? (
                <div className="alerts-empty">
                  <span>
                    {pick('策略触发后，通知会出现在这里。', 'Triggered notifications will appear here.')}
                  </span>
                </div>
              ) : (
                notifications.map((item) => (
                  <button
                    type="button"
                    className={`alerts-notification${item.read_at ? '' : ' unread'}`}
                    key={item.id}
                    onClick={() => void readNotification(item)}
                  >
                    <span className="alerts-notification-dot" aria-hidden />
                    <span>
                      <strong>{item.title}</strong>
                      <span>{item.body}</span>
                      <time>{formatTime(item.created_at)}</time>
                    </span>
                  </button>
                ))
              )}
            </div>
          </section>
        </div>
      )}
    </section>
  );
}
