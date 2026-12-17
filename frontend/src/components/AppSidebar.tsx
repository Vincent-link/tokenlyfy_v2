import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { SidebarHistory } from './SidebarHistory';
import { useAuthContext, useSessionNav } from '../context/TradingContext';
import { useI18n } from '../i18n/I18nContext';

const SHOW_EXECUTION_AUDIT = import.meta.env.VITE_ENABLE_EXECUTION_AUDIT === '1';

const nav = [
  { to: '/discover', labelZh: '发现资产', labelEn: 'Discover', end: false, icon: '✦', requireLogin: false },
  ...(SHOW_EXECUTION_AUDIT
    ? [{ to: '/execution-guard', labelZh: '执行审计', labelEn: 'Execution Audit', end: false, icon: '⛨', requireLogin: false }]
    : []),
  { to: '/portfolio', labelZh: '投资组合', labelEn: 'Portfolio', end: false, icon: '◈', requireLogin: true },
  { to: '/alerts', labelZh: '价格提醒', labelEn: 'Price Alerts', end: false, icon: '♢', requireLogin: true },
];

const SOCIAL_LINKS = [
  { href: import.meta.env.VITE_SOCIAL_X_URL?.trim(), label: 'X', icon: '𝕏' },
  { href: import.meta.env.VITE_SOCIAL_TELEGRAM_URL?.trim(), label: 'Telegram', icon: '✈' },
].filter((item): item is { href: string; label: string; icon: string } => Boolean(item.href));

interface AppSidebarProps {
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

export function AppSidebar({ mobileOpen = false, onCloseMobile }: AppSidebarProps = {}) {
  const { pick } = useI18n();
  const { isLoggedIn } = useAuthContext();
  const { startNewChat, activeSessionId } = useSessionNav();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const onChat = pathname === '/chat' || pathname === '/';

  const goLogin = (from: string) => {
    onCloseMobile?.();
    navigate(`/login?from=${encodeURIComponent(from)}`);
  };

  return (
    <aside
      id="app-sidebar-nav"
      className={`app-sidebar${mobileOpen ? ' is-mobile-open' : ''}`}
      aria-label={pick('主导航与历史对话', 'Primary navigation and chat history')}
    >
      <div className="sidebar-brand">
        <span className="sidebar-logo" aria-hidden>
          ◉
        </span>
        <span className="sidebar-title">Noa</span>
        {onCloseMobile && (
          <button
            type="button"
            className="sidebar-mobile-close"
            aria-label={pick('关闭导航菜单', 'Close navigation menu')}
            onClick={onCloseMobile}
          >
            ×
          </button>
        )}
      </div>

      <nav className="sidebar-nav" aria-label={pick('主导航', 'Primary navigation')}>
        <button
          type="button"
          className={`sidebar-link sidebar-new-chat-link${!activeSessionId && onChat ? ' active' : ''}`}
          onClick={() => {
            onCloseMobile?.();
            startNewChat();
          }}
        >
          <span className="sidebar-icon" aria-hidden>
            ✎
          </span>
          {pick('新对话', 'New Chat')}
        </button>
        {nav.map((item) => {
          const label = pick(item.labelZh, item.labelEn);
          if (item.requireLogin && !isLoggedIn) {
            return (
              <button
                key={item.to}
                type="button"
                className="sidebar-link sidebar-link-disabled"
                title={pick('请先登录', 'Sign in required')}
                onClick={() => goLogin(item.to)}
              >
                <span className="sidebar-icon">{item.icon}</span>
                {label}
              </button>
            );
          }
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              onClick={() => onCloseMobile?.()}
              className={({ isActive }) => `sidebar-link ${isActive ? 'active' : ''}`}
            >
              <span className="sidebar-icon">{item.icon}</span>
              {label}
            </NavLink>
          );
        })}
      </nav>

      {/* 固定在左侧：历史列表独立滚动 */}
      <SidebarHistory onSelectSession={onCloseMobile} />

      {SOCIAL_LINKS.length > 0 && (
        <div className="sidebar-footer">
          {SOCIAL_LINKS.map((item) => (
            <a
              key={item.label}
              href={item.href}
              target="_blank"
              rel="noreferrer noopener"
              className="sidebar-social"
              aria-label={item.label}
            >
              {item.icon}
            </a>
          ))}
        </div>
      )}
    </aside>
  );
}
