import { useAccount, useDisconnect } from 'wagmi';
import { useWallet } from '@solana/wallet-adapter-react';
import { evmChainVisual, SOLANA_CHAIN_VISUAL } from '../lib/chainVisual';

interface UnifiedWalletBarProps {
  onOpenConnectModal: () => void;
}

/** 单链展示：仅显示当前生效连接（EVM 优先于 Solana） */
export function UnifiedWalletBar({ onOpenConnectModal }: UnifiedWalletBarProps) {
  const { address, chain, isConnected } = useAccount();
  const { disconnect: disconnectEvm } = useDisconnect();
  const { publicKey, connected, disconnect: disconnectSol } = useWallet();

  const evmOn = isConnected && !!address;
  const solOn = connected && !!publicKey;

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      /* ignore */
    }
  };

  if (evmOn && address) {
    const cid = chain?.id ?? 0;
    const vis = evmChainVisual(typeof cid === 'number' ? cid : Number(cid) || 0);
    const chainTitle = `${vis.label}${chain?.name && chain.name !== vis.label ? ` (${chain.name})` : ''}`;
    return (
      <div className="wallet-pill">
        <span className="wallet-pill-chain-badge" title={chainTitle}>
          <img className="wallet-pill-chain-icon" src={vis.logoUrl} alt="" width={18} height={18} />
          <span className="wallet-pill-chain-label">{vis.label}</span>
        </span>
        <span className="wallet-pill-addr" title={address}>
          {address.slice(0, 6)}…{address.slice(-4)}
        </span>
        <button type="button" className="wallet-pill-icon" onClick={() => copy(address)} aria-label="复制地址">
          ⧉
        </button>
        <button type="button" className="wallet-pill-disconnect" onClick={() => disconnectEvm()}>
          断开
        </button>
      </div>
    );
  }

  if (solOn && publicKey) {
    const pk = publicKey.toBase58();
    return (
      <div className="wallet-pill">
        <span className="wallet-pill-chain-badge" title="Solana">
          <img className="wallet-pill-chain-icon" src={SOLANA_CHAIN_VISUAL.logoUrl} alt="" width={18} height={18} />
          <span className="wallet-pill-chain-label">{SOLANA_CHAIN_VISUAL.label}</span>
        </span>
        <span className="wallet-pill-addr" title={pk}>
          {pk.slice(0, 4)}…{pk.slice(-4)}
        </span>
        <button type="button" className="wallet-pill-icon" onClick={() => copy(pk)} aria-label="复制地址">
          ⧉
        </button>
        <button type="button" className="wallet-pill-disconnect" onClick={() => disconnectSol()}>
          断开
        </button>
      </div>
    );
  }

  return (
    <div className="wallet-pill wallet-pill-actions">
      <button type="button" className="btn-primary-sm" onClick={onOpenConnectModal}>
        连接钱包
      </button>
    </div>
  );
}
