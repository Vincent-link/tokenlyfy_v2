import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  announceAlertsChanged,
  deletePriceAlert,
  enablePriceAlertPush,
  listAlertNotifications,
  listPriceAlerts,
  markAlertNotificationRead,
  markAllAlertNotificationsRead,
  updatePriceAlert,
  type AlertNotification,
  type PriceAlert,
  type PriceAlertStatus,
} from '../api/alerts';

const STATUS_LABEL: Record<PriceAlertStatus, string> = {
  active: '监控中',
  paused: '已暂停',
  triggered: '已触发',
  cancelled: '已取消',
  expired: '已过期',
};

function formatPrice(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const maximumFractionDigits = value >= 1 ? 4 : value >= 0.01 ? 6 : 10;
  return `$${value.toLocaleString(undefined, { maximumFractionDigits })}`;
}

function formatTime(value?: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function AlertsPage() {
  const navigate = useNavigate();
  const [alerts, setAlerts] = useState<PriceAlert[]>([]);
  const [notifications, setNotifications] = useState<AlertNotification[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');

  const refresh = useCallback(async (showLoading = false) => {
    if (showLoading) setLoading(true);
    try {
      const [alertResult, notificationResult] = await Promise.all([
        listPriceAlerts(),
        listAlertNotifications(false),
      ]);
      setAlerts(alertResult.alerts || []);
      setNotifications(notificationResult.notifications || []);
      setError('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '价格提醒加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh(true);
    const timer = window.setInterval(() => void refresh(), 30_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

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
      const result = await updatePriceAlert(alert.id, status);
      setAlerts((previous) => previous.map((item) => item.id === alert.id ? result.alert : item));
      setFeedback(status === 'active' ? `${alert.symbol} 提醒已恢复。` : `${alert.symbol} 提醒已暂停。`);
      announceAlertsChanged();
    } catch (reason) {
      setFeedback(reason instanceof Error ? reason.message : '更新失败');
    } finally {
      setBusyId('');
    }
  };

  const cancel = async (alert: PriceAlert) => {
    setBusyId(alert.id);
    setFeedback('');
    try {
      const result = await deletePriceAlert(alert.id);
      setAlerts((previous) => previous.map((item) => item.id === alert.id ? result.alert : item));
      setFeedback(`${alert.symbol} 提醒已取消。`);
      announceAlertsChanged();
    } catch (reason) {
      setFeedback(reason instanceof Error ? reason.message : '取消失败');
    } finally {
      setBusyId('');
    }
  };

  const readNotification = async (item: AlertNotification) => {
    if (!item.read_at) {
      await markAlertNotificationRead(item.id).catch(() => undefined);
      setNotifications((previous) => previous.map((value) => (
        value.id === item.id ? { ...value, read_at: new Date().toISOString() } : value
      )));
      announceAlertsChanged();
    }
  };

  const readAll = async () => {
    await markAllAlertNotificationsRead();
    const readAt = new Date().toISOString();
    setNotifications((previous) => previous.map((item) => ({ ...item, read_at: item.read_at || readAt })));
    announceAlertsChanged();
  };

  return (
    <section className="alerts-page">
      <header className="alerts-page-head">
        <div>
          <span className="login-brand-tag">SOLANA · PRICE MONITOR</span>
          <h1>价格提醒</h1>
          <p>价格达到你设定的阈值后发送站内通知。提醒不会自动交易，也不会请求钱包签名。</p>
        </div>
        <button type="button" className="btn-primary-sm" onClick={() => navigate('/chat')}>
          创建新提醒
        </button>
      </header>

      <div className="alerts-summary" aria-label="提醒概览">
        <div><strong>{counts.active}</strong><span>监控中</span></div>
        <div><strong>{counts.paused}</strong><span>已暂停</span></div>
        <div><strong>{counts.triggered}</strong><span>已触发</span></div>
        <div><strong>{counts.unread}</strong><span>未读通知</span></div>
      </div>

      <div className="alerts-guidance">
        <div>
          <strong>用自然语言制定策略</strong>
          <span>在聊天中输入，例如“CATE 跌到 $0.005 时提醒我”，核对条件后点击启用。</span>
        </div>
        <button
          type="button"
          onClick={() => void enablePriceAlertPush()
            .then(() => setFeedback('浏览器后台通知已开启。'))
            .catch((reason) => setFeedback(reason instanceof Error ? reason.message : String(reason)))}
        >
          可选：开启后台通知
        </button>
      </div>

      {feedback && <p className="alerts-feedback" role="status">{feedback}</p>}
      {error && <p className="wallet-connect-error">{error}</p>}
      {loading ? <div className="auth-loading">正在加载价格提醒…</div> : (
        <div className="alerts-layout">
          <section className="alerts-card" aria-labelledby="alerts-strategies-title">
            <header><h2 id="alerts-strategies-title">我的策略</h2><span>{alerts.length} 条</span></header>
            <div className="alerts-strategy-list">
              {alerts.length === 0 ? (
                <div className="alerts-empty">
                  <strong>还没有价格提醒</strong>
                  <span>去聊天中告诉 Noa 代币、方向和目标价格即可。</span>
                </div>
              ) : alerts.map((alert) => (
                <article className="alerts-strategy" key={alert.id}>
                  <div className="alerts-strategy-main">
                    <div>
                      <strong>{alert.symbol}</strong>
                      <span className={`alerts-status status-${alert.status}`}>{STATUS_LABEL[alert.status]}</span>
                    </div>
                    <p>{alert.direction === 'below' ? '跌到或低于' : '涨到或高于'} <b>{formatPrice(alert.threshold_usd)}</b></p>
                  </div>
                  <dl>
                    <div><dt>最近价格</dt><dd>{formatPrice(alert.last_price_usd)}</dd></div>
                    <div><dt>创建时间</dt><dd>{formatTime(alert.created_at)}</dd></div>
                    <div><dt>{alert.status === 'triggered' ? '触发时间' : '有效期至'}</dt><dd>{formatTime(alert.triggered_at || alert.expires_at)}</dd></div>
                    <div><dt>Mint</dt><dd title={alert.mint}>{alert.mint.slice(0, 6)}…{alert.mint.slice(-6)}</dd></div>
                  </dl>
                  {(alert.status === 'active' || alert.status === 'paused') && (
                    <div className="alerts-strategy-actions">
                      <button
                        type="button"
                        disabled={busyId === alert.id}
                        onClick={() => void changeStatus(alert, alert.status === 'active' ? 'paused' : 'active')}
                      >
                        {alert.status === 'active' ? '暂停' : '恢复'}
                      </button>
                      <button type="button" disabled={busyId === alert.id} onClick={() => void cancel(alert)}>取消</button>
                    </div>
                  )}
                </article>
              ))}
            </div>
          </section>

          <section className="alerts-card alerts-notifications" aria-labelledby="alerts-notifications-title">
            <header>
              <h2 id="alerts-notifications-title">站内通知</h2>
              {counts.unread > 0 && <button type="button" onClick={() => void readAll()}>全部已读</button>}
            </header>
            <div className="alerts-notification-list">
              {notifications.length === 0 ? (
                <div className="alerts-empty"><span>策略触发后，通知会出现在这里。</span></div>
              ) : notifications.map((item) => (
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
              ))}
            </div>
          </section>
        </div>
      )}
    </section>
  );
}
