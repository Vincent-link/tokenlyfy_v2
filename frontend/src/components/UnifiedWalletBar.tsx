import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useWallet } from '@solana/wallet-adapter-react';
import { SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';
import { useEmbeddedWallet } from '../context/EmbeddedWalletContext';
import { useAuthContext } from '../context/TradingContext';
import { clusterLabel, isDevnet } from '../lib/solanaCluster';
import { useSolanaWalletConnect } from '../hooks/useSolanaWalletConnect';
import {
  addressFromTradingUserId,
  resolveActiveWalletSession,
} from '../lib/walletAuthStorage';
import { useI18n } from '../i18n/I18nContext';
import { DepositModal } from './DepositModal';
import { ExportWalletGuideModal } from './ExportWalletGuideModal';
import styles from './UnifiedWalletBar.module.css';

/** 顶栏钱包状态栏：支持连接状态、充值二维码、Privy 导出私钥与退出登录 */
export function UnifiedWalletBar() {
  const { pick } = useI18n();
  const { publicKey, connected, disconnect, wallet } = useWallet();
  const embeddedWallet = useEmbeddedWallet();
  const { isLoggedIn, userId, logout, authReady, authError, retryAuth } = useAuthContext();
  const { connectWallet, connecting, connectError } = useSolanaWalletConnect();
  const navigate = useNavigate();
  const location = useLocation();
  const [copyFeedback, setCopyFeedback] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [depositOpen, setDepositOpen] = useState(false);
  const [exportGuideOpen, setExportGuideOpen] = useState(false);
  const [exportingKey, setExportingKey] = useState(false);
  const copyFeedbackTimerRef = useRef<number | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => () => {
    if (copyFeedbackTimerRef.current !== null) {
      window.clearTimeout(copyFeedbackTimerRef.current);
    }
  }, []);

  useEffect(() => {
    setMenuOpen(false);
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!menuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!menuRef.current?.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMenuOpen(false);
      }
    };
    window.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOpen]);

  const showCopyFeedback = (message: string) => {
    setCopyFeedback(message);
    if (copyFeedbackTimerRef.current !== null) {
      window.clearTimeout(copyFeedbackTimerRef.current);
    }
    copyFeedbackTimerRef.current = window.setTimeout(() => {
      setCopyFeedback(null);
      copyFeedbackTimerRef.current = null;
    }, 2200);
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      showCopyFeedback(pick('地址已复制', 'Address copied'));
    } catch {
      showCopyFeedback(pick('复制失败，请手动复制', 'Copy failed — please copy manually'));
    }
  };

  const logoutAndDisconnect = async () => {
    setMenuOpen(false);
    setDepositOpen(false);
    setExportGuideOpen(false);
    logout();
    if (embeddedWallet.authenticated) {
      try {
        await embeddedWallet.logout();
      } catch {
        /* ignore */
      }
    }
    try {
      await disconnect();
    } catch {
      /* ignore */
    }
  };

  const reconnectWallet = async () => {
    try {
      await connectWallet();
    } catch {
      /* connectError is rendered as the button title */
    }
  };

  const handleExportPrivateKey = async () => {
    const exportFn = embeddedWallet.exportWallet;
    if (!exportFn || exportingKey) return;
    setMenuOpen(false);
    setExportingKey(true);
    try {
      await exportFn();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err || '');
      if (msg && !/exited|cancel|closed|user/i.test(msg)) {
        showCopyFeedback(pick('暂时无法打开导出窗口，请稍后重试', 'Unable to open export modal — please retry'));
      }
    } finally {
      setExportingKey(false);
    }
  };

  if (!authReady) {
    return (
      <div className={`${styles.pill} ${styles.actions}`} role="status">
        <span title={authError}>
          {authError
            ? pick('登录服务暂不可用', 'Auth service unavailable')
            : pick('正在验证登录…', 'Checking session…')}
        </span>
        {authError && (
          <button type="button" className={styles.connectBtn} onClick={() => void retryAuth()}>
            {pick('重试验证', 'Retry')}
          </button>
        )}
      </div>
    );
  }

  if (isLoggedIn && userId) {
    const sessionAddress = addressFromTradingUserId(userId) ?? userId;
    const activeWallet = resolveActiveWalletSession({
      userId,
      browserAddress: publicKey?.toBase58(),
      browserConnected: connected,
      browserWalletName: wallet?.adapter.name,
      embeddedAddress: embeddedWallet.address,
      embeddedAuthenticated: embeddedWallet.authenticated,
      embeddedWalletName: embeddedWallet.walletName,
    });
    const connectionState = activeWallet.connectionState;
    const isEmbeddedActive = activeWallet.source === 'embedded';
    const walletLabel =
      connectionState === 'connected'
        ? isEmbeddedActive
          ? pick('内置钱包', 'Embedded')
          : activeWallet.walletName ?? pick('已连接', 'Connected')
        : connectionState === 'mismatch'
          ? pick('账户不一致', 'Account mismatch')
          : pick('待连接', 'Reconnect');
    const connectedLabel = `Solana · ${walletLabel}`;
    const stateClass =
      connectionState === 'disconnected'
        ? styles.disconnected
        : connectionState === 'mismatch'
          ? styles.mismatch
          : '';
    const solscanUrl = `https://solscan.io/account/${encodeURIComponent(sessionAddress)}${
      isDevnet() ? '?cluster=devnet' : ''
    }`;
    const canExportKey = isEmbeddedActive && Boolean(embeddedWallet.exportWallet);

    return (
      <>
        {copyFeedback && (
          <div className={styles.copyToast} role="status" aria-live="polite">
            <span aria-hidden>✓</span> {copyFeedback}
          </div>
        )}
        <div className={styles.wrapper} ref={menuRef}>
          <div className={styles.pill} data-testid="wallet-pill">
            <button
              type="button"
              className={styles.walletTrigger}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
              title={
                connectionState === 'connected'
                  ? isEmbeddedActive
                    ? pick(
                        `${connectedLabel} · Privy 非托管内置钱包（点击查看充值与导出私钥）`,
                        `${connectedLabel} · Privy non-custodial wallet (Deposit / Export key)`,
                      )
                    : pick(
                        `${connectedLabel} · 已连接（点击查看收款与账户菜单）`,
                        `${connectedLabel} · Connected (Deposit / Account menu)`,
                      )
                  : connectionState === 'mismatch'
                    ? pick(
                        '当前钱包地址与签名登录地址不一致，不能交易',
                        'Connected wallet does not match the signed-in session address',
                      )
                    : pick(
                        '登录会话有效，但浏览器钱包尚未连接',
                        'Session is active, but the browser wallet is not connected',
                      )
              }
            >
              <span className={`${styles.chainBadge} ${stateClass}`.trim()}>
                <img className={styles.chainIcon} src={SOLANA_CHAIN_VISUAL.logoUrl} alt="" width={18} height={18} />
                <span className={styles.chainLabel}>{connectedLabel}</span>
              </span>
              {isDevnet() && (
                <span className="subtle small" title="Solana Devnet">
                  {clusterLabel()}
                </span>
              )}
              <span className={styles.addr} title={sessionAddress}>
                {sessionAddress.slice(0, 4)}…{sessionAddress.slice(-4)}
              </span>
              <span className={`${styles.chevron}${menuOpen ? ` ${styles.chevronOpen}` : ''}`} aria-hidden="true">
                ▾
              </span>
            </button>
            <button
              type="button"
              className={styles.iconBtn}
              onClick={() => void copy(sessionAddress)}
              aria-label={pick('复制地址', 'Copy address')}
              title={pick('复制钱包地址', 'Copy wallet address')}
            >
              ⧉
            </button>
            {connectionState === 'disconnected' && (
              <button
                type="button"
                className={styles.connectBtn}
                disabled={connecting}
                onClick={() => void reconnectWallet()}
                title={connectError || pick('连接已登录的 Solana 钱包', 'Reconnect signed-in Solana wallet')}
              >
                {connecting ? pick('连接中…', 'Connecting…') : pick('连接钱包', 'Connect Wallet')}
              </button>
            )}
            <button type="button" className={styles.disconnectBtn} onClick={() => void logoutAndDisconnect()}>
              {pick('退出', 'Sign out')}
            </button>
          </div>

          {menuOpen && (
            <div className={styles.menu} role="menu" aria-label={pick('钱包操作菜单', 'Wallet menu')}>
              <div className={styles.menuHeader}>
                <div className={styles.menuMeta}>
                  {isEmbeddedActive
                    ? pick('非托管内置钱包 (Privy)', 'Non-custodial Embedded Wallet (Privy)')
                    : activeWallet.walletName || pick('Solana 钱包', 'Solana Wallet')}
                </div>
                {isEmbeddedActive && embeddedWallet.email && (
                  <div className={styles.menuEmail}>{embeddedWallet.email}</div>
                )}
                <div className={styles.menuAddrRow}>
                  <code className={styles.menuAddr} title={sessionAddress}>
                    {sessionAddress.slice(0, 6)}…{sessionAddress.slice(-6)}
                  </code>
                  <button
                    type="button"
                    className={styles.menuInlineBtn}
                    onClick={() => void copy(sessionAddress)}
                  >
                    {pick('复制', 'Copy')}
                  </button>
                  <a
                    href={solscanUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={styles.menuSolscan}
                  >
                    Solscan ↗
                  </a>
                </div>
              </div>

              <button
                type="button"
                role="menuitem"
                className={styles.menuItem}
                onClick={() => {
                  setMenuOpen(false);
                  setDepositOpen(true);
                }}
              >
                <span className={styles.menuItemTitle}>
                  {pick('充值 / 收款（二维码）', 'Deposit / Receive QR')}
                </span>
                <span className={styles.menuItemDesc}>
                  {pick('查看 Solana 收款二维码，向此地址转入 SOL 或代币', 'Show Solana QR code to fund this address')}
                </span>
              </button>

              {canExportKey && (
                <button
                  type="button"
                  role="menuitem"
                  className={styles.menuItem}
                  disabled={exportingKey}
                  onClick={() => {
                    setMenuOpen(false);
                    setExportGuideOpen(true);
                  }}
                >
                  <span className={styles.menuItemTitle}>
                    {exportingKey
                      ? pick('正在打开安全导出窗口…', 'Opening secure vault…')
                      : pick('导出私钥（导入 Phantom）', 'Export Private Key (for Phantom)')}
                  </span>
                  <span className={styles.menuItemDesc}>
                    {pick('Privy 隔离安全弹窗展示，切勿泄露给任何人', "Opens Privy's isolated vault — never share your key")}
                  </span>
                </button>
              )}

              <div className={styles.menuDivider} role="separator" />

              <button
                type="button"
                role="menuitem"
                className={`${styles.menuItem} ${styles.menuItemDanger}`}
                onClick={() => void logoutAndDisconnect()}
              >
                <span className={styles.menuItemTitle}>{pick('退出登录', 'Sign out')}</span>
              </button>
            </div>
          )}
        </div>

        <DepositModal
          open={depositOpen}
          address={sessionAddress}
          chainLabel={isDevnet() ? 'Solana Devnet' : 'Solana'}
          onClose={() => setDepositOpen(false)}
        />

        <ExportWalletGuideModal
          open={exportGuideOpen}
          address={sessionAddress}
          exporting={exportingKey}
          onCancel={() => setExportGuideOpen(false)}
          onConfirm={() => {
            setExportGuideOpen(false);
            void handleExportPrivateKey();
          }}
        />
      </>
    );
  }

  return (
    <div className={`${styles.pill} ${styles.actions}`}>
      <button
        type="button"
        className="btn-primary-sm topbar-login-btn"
        onClick={() => navigate(`/login?from=${encodeURIComponent(location.pathname + location.search)}`)}
      >
        {pick('登录', 'Sign in')}
      </button>
    </div>
  );
}
