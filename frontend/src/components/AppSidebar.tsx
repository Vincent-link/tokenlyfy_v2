import { NavLink } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { getChatSessions, type ChatSessionRow } from '../api/sessions';
import { useTradingContext } from '../context/TradingContext';

const nav = [
  { to: '/chat', label: '首页', end: true, icon: '⌂' },
  { to: '/portfolio', label: '投资组合', end: false, icon: '◈' },
  { to: '/arena', label: '交易竞技场', end: false, icon: '▣' },
  { to: '/points', label: '积分', end: false, icon: '◇' },
  { to: '/referral', label: '推荐', end: false, icon: '◎' },
  { to: '/settings', label: '设置', end: false, icon: '⚙' },
  { to: '/history', label: '历史', end: false, icon: '◷' },
];

export function AppSidebar() {
  const { userId, continueChatSession } = useTradingContext();
  const [recent, setRecent] = useState<ChatSessionRow[]>([]);

  useEffect(() => {
    if (!userId) {
      setRecent([]);
      return;
    }
    getChatSessions(userId, 5)
      .then((r) => {
        if (r.ok) setRecent(r.sessions.slice(0, 4));
      })
      .catch(() => setRecent([]));
  }, [userId]);

  return (
    <aside className="app-sidebar">
      <div className="sidebar-brand">
        <span className="sidebar-logo" aria-hidden>
          ◉
        </span>
        <span className="sidebar-title">Tokenlyfy</span>
      </div>
      <nav className="sidebar-nav" aria-label="主导航">
        {nav.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) => `sidebar-link ${isActive ? 'active' : ''}`}
          >
            <span className="sidebar-icon">{item.icon}</span>
            {item.label}
          </NavLink>
        ))}
      </nav>
      {userId && recent.length > 0 && (
        <div className="sidebar-recent">
          <div className="sidebar-recent-title">最近</div>
          <ul>
            {recent.map((s) => (
              <li key={s.session_id}>
                <button type="button" className="sidebar-recent-btn" onClick={() => continueChatSession(s.session_id)}>
                  {(s.title || s.session_id).slice(0, 22)}
                  {(s.title || s.session_id).length > 22 ? '…' : ''}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="sidebar-footer">
        <a href="https://twitter.com" target="_blank" rel="noreferrer noopener" className="sidebar-social" aria-label="X">
          𝕏
        </a>
        <a href="https://telegram.org" target="_blank" rel="noreferrer noopener" className="sidebar-social" aria-label="Telegram">
          ✈
        </a>
      </div>
    </aside>
  );
}
