import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { getChatSessions, type ChatSessionRow } from '../api/sessions';
import { groupSessionsByTime, sessionDisplayTitle } from '../lib/sessionTimeGroups';
import { useTradingContext } from '../context/TradingContext';

interface SidebarHistoryProps {
  /** 侧栏内嵌（默认）或整页模式 */
  variant?: 'sidebar' | 'page';
}

export function SidebarHistory({ variant = 'sidebar' }: SidebarHistoryProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    isLoggedIn,
    userId,
    activeSessionId,
    historyRefreshTick,
    continueChatSession,
  } = useTradingContext();
  const [sessions, setSessions] = useState<ChatSessionRow[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!isLoggedIn || !userId) {
      setSessions([]);
      return;
    }
    setLoading(true);
    getChatSessions(userId, 80)
      .then((r) => {
        if (r.ok) setSessions(r.sessions);
        else setSessions([]);
      })
      .catch(() => setSessions([]))
      .finally(() => setLoading(false));
  }, [isLoggedIn, userId, historyRefreshTick]);

  const groups = groupSessionsByTime(sessions);
  const isPage = variant === 'page';

  const openSession = (sessionId: string) => {
    continueChatSession(sessionId);
    if (location.pathname !== '/chat') navigate('/chat');
  };

  if (!isLoggedIn) {
    if (isPage) {
      return (
        <div className="history-page-empty muted">
          请先完成 Solana 钱包签名登录，以查看历史对话。
        </div>
      );
    }
    return (
      <section className="sidebar-history" aria-label="历史对话">
        <div className="sidebar-history-header">
          <span className="sidebar-history-title">历史对话</span>
        </div>
        <p className="sidebar-history-hint">登录后可查看历史对话</p>
      </section>
    );
  }

  const listBody = (
    <>
      {loading && sessions.length === 0 && (
        <p className="sidebar-history-hint">加载中…</p>
      )}
      {!loading && sessions.length === 0 && (
        <p className="sidebar-history-hint">暂无历史对话</p>
      )}
      {groups.map(({ label, items }) => (
        <div key={label} className="sidebar-history-group">
          <div className="sidebar-history-group-label">{label}</div>
          <ul className="sidebar-history-list">
            {items.map((s) => {
              const title = sessionDisplayTitle(s);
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
        <h2 className="history-page-title">历史</h2>
        <div className="sidebar-history-scroll history-page-scroll">{listBody}</div>
      </div>
    );
  }

  return (
    <section className="sidebar-history" aria-label="历史对话">
      <div className="sidebar-history-header">
        <span className="sidebar-history-title">历史对话</span>
      </div>
      <div className="sidebar-history-scroll">{listBody}</div>
    </section>
  );
}
