import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { SidebarHistory } from './SidebarHistory';
import { useTradingContext } from '../context/TradingContext';

const nav = [
  { to: '/portfolio', label: '投资组合', end: false, icon: '◈', requireLogin: true },
  { to: '/arena', label: '交易竞技场', end: false, icon: '▣', requireLogin: false },
  { to: '/points', label: '积分', end: false, icon: '◇', requireLogin: false },
  { to: '/referral', label: '推荐', end: false, icon: '◎', requireLogin: false },
  { to: '/settings', label: '设置', end: false, icon: '⚙', requireLogin: false },
];

export function AppSidebar() {
  const { isLoggedIn, startNewChat, activeSessionId } = useTradingContext();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const onChat = pathname === '/chat' || pathname === '/';

  const goLogin = (from: string) => {
    navigate(`/login?from=${encodeURIComponent(from)}`);
  };

  return (
    <aside className="app-sidebar" aria-label="主导航与历史对话">
      <div className="sidebar-brand">
        <span className="sidebar-logo" aria-hidden>
          ◉
        </span>
        <span className="sidebar-title">Tokenlyfy</span>
      </div>

      <nav className="sidebar-nav" aria-label="主导航">
        <button
          type="button"
          className={`sidebar-link sidebar-new-chat-link${!activeSessionId && onChat ? ' active' : ''}`}
          onClick={() => startNewChat()}
        >
          <span className="sidebar-icon" aria-hidden>
            ✎
          </span>
          新对话
        </button>
        {nav.map((item) => {
          if (item.requireLogin && !isLoggedIn) {
            return (
              <button
                key={item.to}
                type="button"
                className="sidebar-link sidebar-link-disabled"
                title="请先登录"
                onClick={() => goLogin(item.to)}
              >
                <span className="sidebar-icon">{item.icon}</span>
                {item.label}
              </button>
            );
          }
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `sidebar-link ${isActive ? 'active' : ''}`}
            >
              <span className="sidebar-icon">{item.icon}</span>
              {item.label}
            </NavLink>
          );
        })}
      </nav>

      {/* 固定在左侧：历史列表独立滚动 */}
      <SidebarHistory />

      <div className="sidebar-footer">
        <a href="https://twitter.com" target="_blank" rel="noreferrer noopener" className="sidebar-social" aria-label="X">
          𝕏
        </a>
        <a
          href="https://telegram.org"
          target="_blank"
          rel="noreferrer noopener"
          className="sidebar-social"
          aria-label="Telegram"
        >
          ✈
        </a>
      </div>
    </aside>
  );
}
