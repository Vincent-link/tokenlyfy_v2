import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ALERTS_CHANGED_EVENT,
  enablePriceAlertPush,
  type AlertNotification,
} from '../api/alerts';
import { useAuthContext } from '../context/TradingContext';
import {
  useAlertNotificationsQuery,
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
} from '../hooks/queries/usePriceAlertsQuery';
import { formatNumberLocale } from '../i18n';
import { useI18n } from '../i18n/I18nContext';
import styles from './AlertNotificationCenter.module.css';

export function AlertNotificationCenter() {
  const { locale, pick } = useI18n();
  const { isLoggedIn } = useAuthContext();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [feedback, setFeedback] = useState('');
  const rootRef = useRef<HTMLDivElement>(null);

  const { data: items = [], refetch } = useAlertNotificationsQuery(isLoggedIn);
  const markReadMutation = useMarkNotificationReadMutation();
  const markAllReadMutation = useMarkAllNotificationsReadMutation();

  useEffect(() => {
    if (!isLoggedIn) return undefined;
    const handleChanged = () => {
      void refetch();
    };
    window.addEventListener(ALERTS_CHANGED_EVENT, handleChanged);
    return () => {
      window.removeEventListener(ALERTS_CHANGED_EVENT, handleChanged);
    };
  }, [isLoggedIn, refetch]);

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
    if (!item.read_at) {
      await markReadMutation.mutateAsync(item.id).catch(() => undefined);
    }
    setOpen(false);
    const rawUrl = typeof item.payload?.url === 'string' ? item.payload.url.trim() : '';
    const safeUrl = rawUrl.startsWith('/') && !rawUrl.startsWith('//') ? rawUrl : '/alerts';
    navigate(safeUrl);
  };

  const markAllRead = async () => {
    await markAllReadMutation.mutateAsync().catch(() => undefined);
  };

  return (
    <div className={styles.root} ref={rootRef}>
      <button
        type="button"
        className={styles.trigger}
        aria-label={pick(
          `价格提醒${unread ? `，${unread} 条未读` : ''}`,
          `Price alerts${unread ? `, ${unread} unread` : ''}`,
        )}
        onClick={() => {
          setOpen((value) => !value);
          void refetch();
        }}
      >
        <svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true">
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        {unread > 0 && <span className={styles.badge}>{unread > 9 ? '9+' : unread}</span>}
      </button>
      {open && (
        <section className={styles.panel} aria-label={pick('价格提醒通知', 'Price alert notifications')}>
          <header>
            <div>
              <strong>{pick('站内通知', 'Notifications')}</strong>
              <span>{pick(`${unread} 条未读`, `${unread} unread`)}</span>
            </div>
            {unread > 0 && (
              <button type="button" onClick={() => void markAllRead()}>
                {pick('全部已读', 'Mark all read')}
              </button>
            )}
          </header>
          <button
            type="button"
            className={styles.pushBtn}
            onClick={() =>
              void enablePriceAlertPush()
                .then(() =>
                  setFeedback(
                    pick('浏览器后台通知已开启', 'Browser push notifications enabled'),
                  ),
                )
                .catch((error) => setFeedback(String(error)))
            }
          >
            {pick('开启浏览器通知', 'Enable browser notifications')}
          </button>
          {feedback && <small className={styles.feedback}>{feedback}</small>}
          <div className={styles.list}>
            {items.length === 0 ? (
              <p>{pick('还没有触发的提醒。', 'No triggered alerts yet.')}</p>
            ) : (
              items.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  className={`${styles.item}${item.read_at ? '' : ` ${styles.unread}`}`}
                  onClick={() => void openItem(item)}
                >
                  <strong>{item.title}</strong>
                  <span>{item.body}</span>
                  <time>{new Date(item.created_at).toLocaleString(formatNumberLocale(locale))}</time>
                </button>
              ))
            )}
          </div>
          <button
            type="button"
            className={styles.viewAllBtn}
            onClick={() => { setOpen(false); navigate('/alerts'); }}
          >
            {pick('查看全部提醒与策略', 'View all alerts & rules')}
          </button>
        </section>
      )}
    </div>
  );
}
