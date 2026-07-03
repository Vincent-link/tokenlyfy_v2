import { useWallet } from '@solana/wallet-adapter-react';
import { SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';
import { usePhantomConnect } from '../hooks/usePhantomConnect';
import { clusterLabel, isDevnet } from '../lib/solanaCluster';

/** Phantom（Solana）连接状态与入口 */
export function UnifiedWalletBar() {
  const { publicKey, connected, disconnect } = useWallet();
  const { connectPhantom, connecting, connectError } = usePhantomConnect();

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      /* ignore */
    }
  };

  if (connected && publicKey) {
    const pk = publicKey.toBase58();
    return (
      <div className="wallet-pill">
        <span className="wallet-pill-chain-badge" title="Phantom · Solana">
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
    <div className="wallet-pill wallet-pill-actions wallet-pill-connect-wrap">
      <button
        type="button"
        className="btn-primary-sm"
        disabled={connecting}
        onClick={() => void connectPhantom()}
      >
        {connecting ? '连接中…' : '连接 Phantom'}
      </button>
      {connectError && (
        <p className="wallet-connect-error small" role="alert" style={{ whiteSpace: 'pre-wrap' }}>
          {connectError}
        </p>
      )}
    </div>
  );
}
