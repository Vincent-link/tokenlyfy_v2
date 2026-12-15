import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useWallet } from '@solana/wallet-adapter-react';
import { SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';
import { useAuthContext } from '../context/TradingContext';
import { clusterLabel, isDevnet } from '../lib/solanaCluster';
import { useSolanaWalletConnect } from '../hooks/useSolanaWalletConnect';
import {
  addressFromTradingUserId,
  getWalletSessionConnectionState,
} from '../lib/walletAuthStorage';
import styles from './UnifiedWalletBar.module.css';

/** heyelsa 风格顶栏：未登录显示 Login；已登录显示缩写地址 */
export function UnifiedWalletBar() {
  const { publicKey, connected, disconnect, wallet } = useWallet();
  const { isLoggedIn, userId, logout, authReady, authError, retryAuth } = useAuthContext();
  const { connectWallet, connecting, connectError } = useSolanaWalletConnect();
  const navigate = useNavigate();
  const location = useLocation();
  const [copyFeedback, setCopyFeedback] = useState<string | null>(null);
  const copyFeedbackTimerRef = useRef<number | null>(null);

  useEffect(() => () => {
    if (copyFeedbackTimerRef.current !== null) {
      window.clearTimeout(copyFeedbackTimerRef.current);
    }
  }, []);

  const showCopyFeedback = (message: string) => {
    setCopyFeedback(message);
    if (copyFeedbackTimerRef.current !== null) {
      window.clearTimeout(copyFeedbackTimerRef.current);
    }
    copyFeedbackTimerRef.current = window.setTimeout(() => {
      setCopyFeedback(null);
      copyFeedbackTimerRef.current = null;
    }, 1800);
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      showCopyFeedback('地址已复制');
    } catch {
      showCopyFeedback('复制失败，请手动复制');
    }
  };

  const logoutAndDisconnect = async () => {
    logout();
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

  if (!authReady) {
    return <div className={`${styles.pill} ${styles.actions}`} role="status">
      <span title={authError}>{authError ? '登录服务暂不可用' : '正在验证登录…'}</span>
      {authError && <button type="button" className={styles.connectBtn}
        onClick={() => void retryAuth()}>重试验证</button>}
    </div>;
  }

  if (isLoggedIn && userId) {
    const sessionAddress = addressFromTradingUserId(userId) ?? userId;
    const walletAddress = publicKey?.toBase58();
    const connectionState = getWalletSessionConnectionState(userId, walletAddress, connected);
    const walletLabel =
      connectionState === 'connected'
        ? wallet?.adapter.name ?? '已连接'
        : connectionState === 'mismatch'
          ? '账户不一致'
          : '待连接';
    const connectedLabel = `Solana · ${walletLabel}`;
    const stateClass =
      connectionState === 'disconnected'
        ? styles.disconnected
        : connectionState === 'mismatch'
          ? styles.mismatch
          : '';
    return (
      <>
        {copyFeedback && (
          <div className={styles.copyToast} role="status" aria-live="polite">
            <span aria-hidden>✓</span> {copyFeedback}
          </div>
        )}
        <div className={styles.pill} data-testid="wallet-pill">
        <span
          className={`${styles.chainBadge} ${stateClass}`.trim()}
          title={
            connectionState === 'connected'
              ? `${connectedLabel} · 已连接`
              : connectionState === 'mismatch'
                ? '当前钱包地址与签名登录地址不一致，不能交易'
                : '登录会话有效，但浏览器钱包尚未连接'
          }
        >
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
        <button type="button" className={styles.iconBtn} onClick={() => copy(sessionAddress)} aria-label="复制地址">
          ⧉
        </button>
        {connectionState === 'disconnected' && (
          <button
            type="button"
            className={styles.connectBtn}
            disabled={connecting}
            onClick={() => void reconnectWallet()}
            title={connectError || '连接已登录的 Solana 钱包'}
          >
            {connecting ? '连接中…' : '连接钱包'}
          </button>
        )}
        <button type="button" className={styles.disconnectBtn} onClick={() => void logoutAndDisconnect()}>
          退出
        </button>
        </div>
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
        Login
      </button>
    </div>
  );
}
