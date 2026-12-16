import { useEffect, useMemo, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuthContext } from '../context/TradingContext';
import { useWeb3Login } from '../hooks/useWeb3Login';
import { normalizeChatAssets } from '../lib/chatAssets';

function safeRedirectPath(raw: string | null): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//')) return '/chat';
  return raw;
}

/** Solana Wallet Standard login: Phantom, Backpack and compatible wallets. */
export function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const returnState = useMemo(() => {
    const draft = location.state as { draftMessage?: string; selected_assets?: unknown } | null;
    return draft && typeof draft.draftMessage === 'string'
      ? { draftMessage: draft.draftMessage, selected_assets: normalizeChatAssets(draft.selected_assets) }
      : undefined;
  }, [location.state]);
  const [params] = useSearchParams();
  const from = safeRedirectPath(params.get('from'));
  const { isLoggedIn, authReady, authError, retryAuth, authNotice, clearAuthNotice, onWeb3Login } = useAuthContext();
  const {
    loginWithSignature,
    signingIn,
    connectingWallet,
    connectingWalletName,
    loginError,
    availableWallets,
  } = useWeb3Login();
  const [activeWallet, setActiveWallet] = useState<string | null>(null);
  const [showAllWallets, setShowAllWallets] = useState(false);

  const MAX_PRIMARY_WALLETS = 4;
  const visibleWallets = showAllWallets
    ? availableWallets
    : availableWallets.slice(0, MAX_PRIMARY_WALLETS);
  const hiddenWalletCount = Math.max(0, availableWallets.length - visibleWallets.length);

  useEffect(() => {
    if (authReady && isLoggedIn) {
      navigate(from, { replace: true, state: returnState });
    }
  }, [authReady, isLoggedIn, from, navigate, returnState]);

  const handleWalletLogin = async (walletName?: string) => {
    setActiveWallet(walletName ?? null);
    const res = await loginWithSignature(walletName);
    if (res) {
      onWeb3Login?.(res.userId);
      navigate(from, { replace: true, state: returnState });
    }
    setActiveWallet(null);
  };

  const busy = signingIn || connectingWallet || !authReady;

  return (
    <div className="login-page">
      <div className="login-page-left">
        <div className="login-brand-mark" aria-hidden>
          <span className="login-brand-rings" />
          <span className="login-brand-icon">◉</span>
        </div>
        <div className="login-brand-copy">
          <span className="login-brand-tag">Noa · Solana 链上交易助手</span>
          <h1 className="login-brand-title">更有把握地探索和交易链上资产</h1>
          <p className="login-brand-desc">
            Noa 帮你探索 Solana 资产、理解风险、核对报价和准备交易；每笔交易仍由你在钱包中确认并签名。
          </p>
        </div>
      </div>

      <div className="login-page-right">
        <h2 className="login-form-title">欢迎登录</h2>
        <p className="login-form-sub">使用 Solana 钱包签名登录（不发交易、不消耗 Gas）</p>

        {!authReady && <div className="login-session-notice" role="status">
          <span>{authError || '正在验证登录状态…'}</span>
          {authError && (
            <button
              type="button"
              className="login-session-retry"
              onClick={() => void retryAuth()}
            >
              重试验证
            </button>
          )}
        </div>}
        {authNotice && (
          <div className="login-session-notice" role="status">
            <span>{authNotice}</span>
            <button type="button" onClick={clearAuthNotice} aria-label="关闭登录提示">
              ×
            </button>
          </div>
        )}

        {availableWallets.length > 0 && (
          <div className={`login-wallet-list${showAllWallets ? ' is-expanded' : ''}`}>
            {visibleWallets.map(({ adapter }) => (
              <button
                key={adapter.name}
                type="button"
                className="login-wallet-btn login-wallet-btn-phantom"
                disabled={busy}
                onClick={() => void handleWalletLogin(adapter.name)}
              >
                <img src={adapter.icon} alt="" width={22} height={22} className="login-wallet-icon" />
                {activeWallet === adapter.name && signingIn
                  ? `等待 ${adapter.name} 签名…`
                  : connectingWalletName === adapter.name
                    ? `连接 ${adapter.name}…`
                    : `连接 ${adapter.name}`}
              </button>
            ))}
          </div>
        )}

        {availableWallets.length > MAX_PRIMARY_WALLETS && (
          <button
            type="button"
            className="login-wallet-more-btn"
            aria-expanded={showAllWallets}
            onClick={() => setShowAllWallets((prev) => !prev)}
          >
            {showAllWallets ? '收起其他钱包' : `展开更多钱包（+${hiddenWalletCount}）`}
          </button>
        )}

        {availableWallets.length === 0 && (
          <>
            <button
              type="button"
              className="login-wallet-btn login-wallet-btn-phantom"
              disabled={busy}
              onClick={() => void handleWalletLogin('Phantom')}
            >
              {connectingWalletName === 'Phantom' ? '正在检测 Phantom…' : '重新检测 Phantom'}
            </button>
            {!loginError && (
              <p className="subtle small login-wallet-hint">
                未检测到钱包插件。请先安装并启用 Phantom 或 Backpack，解锁后刷新页面再试。
              </p>
            )}
          </>
        )}

        {loginError && (
          <p className="wallet-connect-error small login-form-error" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
            {loginError}
          </p>
        )}

        <p className="login-form-divider">使用说明</p>
        <p className="login-form-note subtle small">
          当前仅支持 Solana，兼容 Phantom、Backpack 及 Wallet Standard 钱包。登录签名不是链上交易。
        </p>

        <p className="login-form-legal subtle small">
          当前为测试版本；继续即表示你了解链上交易风险，所有交易仍需钱包确认签名。
        </p>

        <Link to="/chat" className="login-skip subtle small">
          暂不登录，先浏览首页 →
        </Link>
      </div>
    </div>
  );
}
