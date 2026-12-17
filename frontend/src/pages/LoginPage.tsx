import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { LanguageToggle } from '../components/LanguageToggle';
import { EmbeddedWalletSection } from '../components/login/EmbeddedWalletSection';
import { WalletInstallGuide } from '../components/login/WalletInstallGuide';
import { useEmbeddedWallet } from '../context/EmbeddedWalletContext';
import { useAuthContext } from '../context/TradingContext';
import { useWeb3Login } from '../hooks/useWeb3Login';
import { useI18n } from '../i18n/I18nContext';
import { normalizeChatAssets } from '../lib/chatAssets';
import {
  buildPhantomBrowseUrl,
  detectClientEnvironment,
} from '../lib/walletInstallGuide';

const SHOW_EXECUTION_AUDIT = import.meta.env.VITE_ENABLE_EXECUTION_AUDIT === '1';
const PENDING_PRIVY_SIWS_KEY = 'noa_pending_privy_siws';

function readPendingPrivySiws(): boolean {
  try {
    return typeof window !== 'undefined' && window.sessionStorage.getItem(PENDING_PRIVY_SIWS_KEY) === '1';
  } catch {
    return false;
  }
}

function writePendingPrivySiws(pending: boolean): void {
  try {
    if (typeof window === 'undefined') return;
    if (pending) window.sessionStorage.setItem(PENDING_PRIVY_SIWS_KEY, '1');
    else window.sessionStorage.removeItem(PENDING_PRIVY_SIWS_KEY);
  } catch {
    /* ignore */
  }
}

function safeRedirectPath(raw: string | null): string {
  if (!raw || !raw.startsWith('/') || raw.startsWith('//')) return '/chat';
  return raw;
}

/** Solana Wallet Standard login: Phantom, Backpack and compatible wallets. */
export function LoginPage() {
  const { pick } = useI18n();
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
  const embeddedWallet = useEmbeddedWallet();
  const {
    loginWithSignature,
    loginWithExternalSigner,
    signingIn,
    connectingWallet,
    connectingWalletName,
    loginError,
    availableWallets,
  } = useWeb3Login();
  const [activeWallet, setActiveWallet] = useState<string | null>(null);
  const [showAllWallets, setShowAllWallets] = useState(false);
  const [installTarget, setInstallTarget] = useState<string | null>(null);
  const [returnedAfterInstall, setReturnedAfterInstall] = useState(false);
  const pendingEmbeddedSiwsRef = useRef(readPendingPrivySiws());

  const embeddedEnabled = embeddedWallet.enabled;
  const embeddedReady = embeddedWallet.ready;
  const embeddedAuthenticated = embeddedWallet.authenticated;
  const embeddedCreatingWallet = embeddedWallet.creatingWallet;
  const embeddedWalletError = embeddedWallet.walletError;
  const embeddedAddress = embeddedWallet.address;
  const embeddedEmail = embeddedWallet.email;
  const embeddedWalletName = embeddedWallet.walletName;
  const embeddedSignMessage = embeddedWallet.signMessage;
  const embeddedModalOpen = embeddedWallet.modalOpen;
  const embeddedLoginErrorCount = embeddedWallet.loginErrorCount;
  const wasEmbeddedModalOpenRef = useRef(false);
  const lastLoginErrorCountRef = useRef(embeddedLoginErrorCount);

  const clientEnv = useMemo(() => {
    if (typeof navigator === 'undefined') {
      return detectClientEnvironment('');
    }
    const nav = navigator as Navigator & { brave?: unknown };
    return detectClientEnvironment(navigator.userAgent, Boolean(nav.brave));
  }, []);

  const phantomBrowseUrl = useMemo(() => {
    if (typeof window === 'undefined' || !clientEnv.isMobile) return null;
    return buildPhantomBrowseUrl(window.location.href);
  }, [clientEnv.isMobile]);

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

  useEffect(() => {
    if (!installTarget || availableWallets.length > 0 || typeof document === 'undefined') {
      return;
    }
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        setReturnedAfterInstall(true);
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => document.removeEventListener('visibilitychange', handleVisibilityChange);
  }, [installTarget, availableWallets.length]);

  const completeEmbeddedLogin = useCallback(
    async (address: string, signMessage: (message: Uint8Array) => Promise<Uint8Array>) => {
      const res = await loginWithExternalSigner({
        address,
        walletName: embeddedWalletName,
        signMessage,
      });
      if (res) {
        onWeb3Login?.(res.userId);
        navigate(from, { replace: true, state: returnState });
      }
    },
    [embeddedWalletName, from, loginWithExternalSigner, navigate, onWeb3Login, returnState],
  );

  useEffect(() => {
    const modalClosedUnauthenticated =
      wasEmbeddedModalOpenRef.current && !embeddedModalOpen && !embeddedAuthenticated;
    wasEmbeddedModalOpenRef.current = embeddedModalOpen;
    const loginErrored =
      embeddedLoginErrorCount !== lastLoginErrorCountRef.current && !embeddedAuthenticated;
    lastLoginErrorCountRef.current = embeddedLoginErrorCount;
    if ((modalClosedUnauthenticated || loginErrored) && pendingEmbeddedSiwsRef.current) {
      pendingEmbeddedSiwsRef.current = false;
      writePendingPrivySiws(false);
    }
  }, [embeddedAuthenticated, embeddedLoginErrorCount, embeddedModalOpen]);

  useEffect(() => {
    if (
      !pendingEmbeddedSiwsRef.current ||
      !embeddedAuthenticated ||
      !embeddedAddress ||
      !embeddedSignMessage ||
      signingIn ||
      isLoggedIn ||
      !authReady
    ) {
      return;
    }
    pendingEmbeddedSiwsRef.current = false;
    writePendingPrivySiws(false);
    void completeEmbeddedLogin(embeddedAddress, embeddedSignMessage);
  }, [
    authReady,
    completeEmbeddedLogin,
    embeddedAddress,
    embeddedAuthenticated,
    embeddedSignMessage,
    isLoggedIn,
    signingIn,
  ]);

  const handleEmbeddedLoginClick = () => {
    pendingEmbeddedSiwsRef.current = true;
    writePendingPrivySiws(true);
    embeddedWallet.login();
  };

  const handleEmbeddedSwitchAccount = async () => {
    pendingEmbeddedSiwsRef.current = false;
    writePendingPrivySiws(false);
    await embeddedWallet.logout();
  };

  const handleWalletLogin = async (walletName?: string) => {
    pendingEmbeddedSiwsRef.current = false;
    writePendingPrivySiws(false);
    setActiveWallet(walletName ?? null);
    const res = await loginWithSignature(walletName);
    if (res) {
      onWeb3Login?.(res.userId);
      navigate(from, { replace: true, state: returnState });
    }
    setActiveWallet(null);
  };

  const handleInstallClick = (walletName: string) => {
    setInstallTarget(walletName);
    setReturnedAfterInstall(false);
  };

  const handleRefreshPage = () => {
    if (typeof window !== 'undefined') {
      window.location.reload();
    }
  };

  const busy = signingIn || connectingWallet || !authReady;

  const installGuideSection = (
    <WalletInstallGuide
      clientEnv={clientEnv}
      phantomBrowseUrl={phantomBrowseUrl}
      installTarget={installTarget}
      returnedAfterInstall={returnedAfterInstall}
      busy={busy}
      connectingWalletName={connectingWalletName}
      onInstallClick={handleInstallClick}
      onRefreshPage={handleRefreshPage}
      onRedetect={() => void handleWalletLogin(installTarget ?? 'Phantom')}
    />
  );

  return (
    <div className="login-page">
      <div className="login-page-left">
        <div className="login-brand-mark" aria-hidden>
          <span className="login-brand-rings" />
          <span className="login-brand-icon">◉</span>
        </div>
        <div className="login-brand-copy">
          <span className="login-brand-tag">
            {pick('Noa · Solana 链上交易助手', 'Noa · Solana On-Chain Trading Assistant')}
          </span>
          <h1 className="login-brand-title">
            {pick('更有把握地探索和交易链上资产', 'Explore and Trade On-Chain Assets with Confidence')}
          </h1>
          <p className="login-brand-desc">
            {pick(
              'Noa 帮你探索 Solana 资产、理解风险、核对报价和准备交易；每笔交易仍由你在钱包中确认并签名。',
              'Noa helps you discover Solana tokens, audit execution risk, verify swap quotes, and prepare transactions — while every transaction remains strictly signed in your wallet.',
            )}
          </p>
        </div>
      </div>

      <div className="login-page-right">
        <div className="login-page-topbar">
          <LanguageToggle />
        </div>

        <h2 className="login-form-title">{pick('欢迎登录', 'Welcome Back')}</h2>
        <p className="login-form-sub">
          {embeddedEnabled
            ? pick(
                '邮箱 / Google 一键创建 Solana 钱包，或使用已有浏览器钱包签名登录',
                'Sign in with Email or Google (instant Solana wallet) or connect an existing wallet',
              )
            : pick(
                '使用 Solana 钱包签名登录（不发交易、不消耗 Gas）',
                'Sign in with your Solana wallet (off-chain signature, no gas required)',
              )}
        </p>

        {!authReady && (
          <div className="login-session-notice" role="status">
            <span>{authError || pick('正在验证登录状态…', 'Checking session status…')}</span>
            {authError && (
              <button
                type="button"
                className="login-session-retry"
                onClick={() => void retryAuth()}
              >
                {pick('重试验证', 'Retry')}
              </button>
            )}
          </div>
        )}
        {authNotice && (
          <div className="login-session-notice" role="status">
            <span>{authNotice}</span>
            <button
              type="button"
              onClick={clearAuthNotice}
              aria-label={pick('关闭登录提示', 'Dismiss sign-in notice')}
            >
              ×
            </button>
          </div>
        )}

        {embeddedEnabled && (
          <EmbeddedWalletSection
            ready={embeddedReady}
            authenticated={embeddedAuthenticated}
            creatingWallet={embeddedCreatingWallet}
            walletError={embeddedWalletError}
            address={embeddedAddress}
            email={embeddedEmail}
            walletName={embeddedWalletName}
            signMessage={embeddedSignMessage}
            busy={busy}
            signingIn={signingIn}
            connectingWallet={connectingWallet}
            onLoginClick={handleEmbeddedLoginClick}
            onRetryWalletSetup={() => void embeddedWallet.retryWalletSetup()}
            onCompleteLogin={(address, signMessage) => void completeEmbeddedLogin(address, signMessage)}
            onSwitchAccount={() => void handleEmbeddedSwitchAccount()}
          />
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
                  ? pick(`等待 ${adapter.name} 签名…`, `Waiting for ${adapter.name} signature…`)
                  : connectingWalletName === adapter.name
                    ? pick(`连接 ${adapter.name}…`, `Connecting ${adapter.name}…`)
                    : pick(`连接 ${adapter.name}`, `Connect ${adapter.name}`)}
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
            {showAllWallets
              ? pick('收起其他钱包', 'Show fewer wallets')
              : pick(`展开更多钱包（+${hiddenWalletCount}）`, `Show more wallets (+${hiddenWalletCount})`)}
          </button>
        )}

        {availableWallets.length === 0 && (
          embeddedEnabled ? (
            <details className="login-install-collapsible">
              <summary>
                {pick(
                  '未检测到 Phantom 等插件钱包 · 查看官方安装引导',
                  'No browser wallet extension detected · Install Phantom / Backpack',
                )}
              </summary>
              {installGuideSection}
            </details>
          ) : (
            installGuideSection
          )
        )}

        {loginError && (
          <p className="wallet-connect-error small login-form-error" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
            {loginError}
          </p>
        )}

        <p className="login-form-divider">{pick('使用说明', 'HOW IT WORKS')}</p>
        <p className="login-form-note subtle small">
          {embeddedEnabled
            ? pick(
                '支持通过邮箱 / Google 自动创建非托管 Solana 钱包（Privy），也兼容 Phantom、Backpack 等 Wallet Standard 浏览器钱包。Noa 不会索要助记词；登录签名仅用于验证地址，不是链上交易。',
                'Supports instant non-custodial Solana wallets via Email or Google (Privy), as well as Phantom, Backpack, and Wallet Standard browser wallets. Noa never asks for your seed phrase; sign-in only verifies address ownership and sends no on-chain transaction.',
              )
            : pick(
                '当前仅支持 Solana，兼容 Phantom、Backpack 及 Wallet Standard 钱包。Noa 不会索要助记词；登录签名仅用于验证地址，不是链上交易。',
                'Solana only, compatible with Phantom, Backpack, and Wallet Standard wallets. Noa never asks for your seed phrase; sign-in only verifies address ownership and sends no on-chain transaction.',
              )}
        </p>

        <p className="login-form-legal subtle small">
          {pick(
            '当前为测试版本；继续即表示你了解链上交易风险，所有交易仍需钱包确认签名。',
            'Beta preview. By continuing, you acknowledge on-chain trading risks; every transaction still requires your explicit wallet signature.',
          )}
        </p>

        <div className="login-skip-row">
          <Link to="/chat" className="login-skip subtle small">
            {pick('暂不登录，先浏览首页 →', 'Continue without signing in →')}
          </Link>
          {SHOW_EXECUTION_AUDIT && (
            <Link to="/execution-guard" className="login-skip subtle small">
              {pick('免钱包体验风险审计 →', 'Try Execution Audit (no wallet) →')}
            </Link>
          )}
        </div>
      </div>
    </div>
  );
}
