import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ALERTS_CHANGED_EVENT,
  announceAlertsChanged,
  enablePriceAlertPush,
  listAlertNotifications,
  markAllAlertNotificationsRead,
  markAlertNotificationRead,
  type AlertNotification,
} from '../api/alerts';
import { useTradingContext } from '../context/TradingContext';

export function AlertNotificationCenter() {
  const { isLoggedIn } = useTradingContext();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AlertNotification[]>([]);
  const [feedback, setFeedback] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);

  const refresh = useCallback(() => {
    if (!isLoggedIn) return;
    void listAlertNotifications(false).then((result) => {
      if (result.ok) setItems(result.notifications || []);
    }).catch(() => undefined);
  }, [isLoggedIn]);

  useEffect(() => {
    refresh();
    if (!isLoggedIn) return undefined;
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener(ALERTS_CHANGED_EVENT, refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(ALERTS_CHANGED_EVENT, refresh);
    };
  }, [isLoggedIn, refresh]);

  useEffect(() => {
    const close = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  if (!isLoggedIn) return null;
  const unread = items.filter((item) => !item.read_at).length;

  const openItem = async (item: AlertNotification) => {
    if (!item.read_at) await markAlertNotificationRead(item.id).catch(() => undefined);
    setItems((previous) => previous.map((value) => (
      value.id === item.id ? { ...value, read_at: new Date().toISOString() } : value
    )));
    announceAlertsChanged();
    setOpen(false);
    const rawUrl = typeof item.payload?.url === 'string' ? item.payload.url.trim() : '';
    const safeUrl = rawUrl.startsWith('/') && !rawUrl.startsWith('//') ? rawUrl : '/alerts';
    navigate(safeUrl);
  };

  const markAllRead = async () => {
    await markAllAlertNotificationsRead().catch(() => undefined);
    const readAt = new Date().toISOString();
    setItems((previous) => previous.map((item) => ({ ...item, read_at: item.read_at || readAt })));
    announceAlertsChanged();
  };

  return (
    <div className="alert-center" ref={rootRef}>
      <button
        type="button"
        className="alert-center-button"
        aria-label={`价格提醒${unread ? `，${unread} 条未读` : ''}`}
        onClick={() => { setOpen((value) => !value); refresh(); }}
      >
        <svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true">
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        {unread > 0 && <span className="alert-center-badge">{unread > 9 ? '9+' : unread}</span>}
      </button>
      {open && (
        <section className="alert-center-panel" aria-label="价格提醒通知">
          <header>
            <div><strong>站内通知</strong><span>{unread} 条未读</span></div>
            {unread > 0 && <button type="button" onClick={() => void markAllRead()}>全部已读</button>}
          </header>
          <button
            type="button"
            className="alert-center-push"
            onClick={() => void enablePriceAlertPush()
              .then(() => setFeedback('浏览器后台通知已开启'))
              .catch((error) => setFeedback(String(error)))}
          >
            开启浏览器通知
          </button>
          {feedback && <small className="alert-center-feedback">{feedback}</small>}
          <div className="alert-center-list">
            {items.length === 0 ? <p>还没有触发的提醒。</p> : items.map((item) => (
              <button
                type="button"
                key={item.id}
                className={`alert-center-item${item.read_at ? '' : ' unread'}`}
                onClick={() => void openItem(item)}
              >
                <strong>{item.title}</strong>
                <span>{item.body}</span>
                <time>{new Date(item.created_at).toLocaleString()}</time>
              </button>
            ))}
          </div>
          <button
            type="button"
            className="alert-center-view-all"
            onClick={() => { setOpen(false); navigate('/alerts'); }}
          >
            查看全部提醒与策略
          </button>
        </section>
      )}
    </div>
  );
}
