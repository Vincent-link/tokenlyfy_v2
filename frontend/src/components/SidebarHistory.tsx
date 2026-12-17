import { useLocation, useNavigate } from 'react-router-dom';
import { groupSessionsByTime, sessionDisplayTitle } from '../lib/sessionTimeGroups';
import {
  useAuthContext,
  useRefreshSignals,
  useSessionNav,
} from '../context/TradingContext';
import { useSessionListQuery } from '../hooks/queries/useSessionListQuery';
import { useI18n } from '../i18n/I18nContext';

interface SidebarHistoryProps {
  /** 侧栏内嵌（默认）或整页模式 */
  variant?: 'sidebar' | 'page';
  onSelectSession?: () => void;
}

export function SidebarHistory({ variant = 'sidebar', onSelectSession }: SidebarHistoryProps) {
  const { locale, pick } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const { isLoggedIn, userId } = useAuthContext();
  const { historyRefreshTick } = useRefreshSignals();
  const { activeSessionId, continueChatSession } = useSessionNav();
  const { data: sessions = [], isLoading: loading } = useSessionListQuery(
    userId,
    isLoggedIn,
    historyRefreshTick,
  );

  const groups = groupSessionsByTime(sessions, locale);
  const isPage = variant === 'page';

  const openSession = (sessionId: string) => {
    onSelectSession?.();
    continueChatSession(sessionId);
    if (location.pathname !== '/chat') navigate('/chat');
  };

  if (!isLoggedIn) {
    if (isPage) {
      return (
        <div className="history-page-empty muted">
          {pick(
            '请先完成 Solana 钱包签名登录，以查看历史对话。',
            'Sign in with your Solana wallet to view chat history.',
          )}
        </div>
      );
    }
    return (
      <section className="sidebar-history" aria-label={pick('历史对话', 'Chat History')}>
        <div className="sidebar-history-header">
          <span className="sidebar-history-title">{pick('历史对话', 'Chat History')}</span>
        </div>
        <p className="sidebar-history-hint">{pick('登录后可查看历史对话', 'Sign in to view history')}</p>
      </section>
    );
  }

  const listBody = (
    <>
      {loading && sessions.length === 0 && (
        <p className="sidebar-history-hint">{pick('加载中…', 'Loading…')}</p>
      )}
      {!loading && sessions.length === 0 && (
        <p className="sidebar-history-hint">{pick('暂无历史对话', 'No chat history yet')}</p>
      )}
      {groups.map(({ label, items }) => (
        <div key={label} className="sidebar-history-group">
          <div className="sidebar-history-group-label">{label}</div>
          <ul className="sidebar-history-list">
            {items.map((s) => {
              const title = sessionDisplayTitle(s, locale);
              const active = activeSessionId === s.session_id;
              return (
                <li key={s.session_id}>
                  <button
                    type="button"
                    className={`sidebar-history-item${active ? ' active' : ''}`}
                    title={title}
                    onClick={() => openSession(s.session_id)}
                  >
                    <span className="sidebar-history-item-icon" aria-hidden>
                      ◌
                    </span>
                    <span className="sidebar-history-item-text">{title}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </>
  );

  if (isPage) {
    return (
      <div className="history-page dark-panel">
        <h2 className="history-page-title">{pick('历史', 'History')}</h2>
        <div className="sidebar-history-scroll history-page-scroll">{listBody}</div>
      </div>
    );
  }

  return (
    <section className="sidebar-history" aria-label={pick('历史对话', 'Chat History')}>
      <div className="sidebar-history-header">
        <span className="sidebar-history-title">{pick('历史对话', 'Chat History')}</span>
      </div>
      <div className="sidebar-history-scroll">{listBody}</div>
    </section>
  );
}
