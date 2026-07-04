import { Link } from 'react-router-dom';
import { useWallet } from '@solana/wallet-adapter-react';
import { SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';
import { useTradingContext } from '../context/TradingContext';
import { clusterLabel, isDevnet } from '../lib/solanaCluster';

/** heyelsa 风格顶栏：未登录显示 Login；已登录显示缩写地址 */
export function UnifiedWalletBar() {
  const { publicKey, connected, disconnect } = useWallet();
  const { isLoggedIn, userId } = useTradingContext();

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      /* ignore */
    }
  };

  if (isLoggedIn && connected && publicKey && userId) {
    const pk = publicKey.toBase58();
    return (
      <div className="wallet-pill">
        <span className="wallet-pill-chain-badge" title="Phantom · 已登录">
          <img className="wallet-pill-chain-icon" src={SOLANA_CHAIN_VISUAL.logoUrl} alt="" width={18} height={18} />
          <span className="wallet-pill-chain-label">Phantom</span>
        </span>
        {isDevnet() && (
          <span className="wallet-pill-devnet subtle small" title="Solana Devnet">
            {clusterLabel()}
          </span>
        )}
        <span className="wallet-pill-addr" title={pk}>
          {pk.slice(0, 4)}…{pk.slice(-4)}
        </span>
        <button type="button" className="wallet-pill-icon" onClick={() => copy(pk)} aria-label="复制地址">
          ⧉
        </button>
        <button type="button" className="wallet-pill-disconnect" onClick={() => disconnect()}>
          断开
        </button>
      </div>
    );
  }

  return (
    <div className="wallet-pill wallet-pill-actions">
      <Link to="/login" className="btn-primary-sm topbar-login-btn">
        Login
      </Link>
    </div>
  );
}
