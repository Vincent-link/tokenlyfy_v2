import { useWeb3Modal } from '@web3modal/wagmi/react';
import { useConnect } from 'wagmi';
import { useWalletModal } from '@solana/wallet-adapter-react-ui';

interface ConnectWalletModalProps {
  open: boolean;
  reason?: string;
  onClose: () => void;
}

const HAS_WC = Boolean(import.meta.env.VITE_WALLETCONNECT_PROJECT_ID);

/** 仅在有 projectId 时挂载，避免未初始化 Web3Modal 时调用 useWeb3Modal */
function EvmPluginButton({ onAfterOpen }: { onAfterOpen: () => void }) {
  const { open } = useWeb3Modal();
  return (
    <button
      type="button"
      className="btn-connect-plugin"
      onClick={() => {
        open();
        onAfterOpen();
      }}
    >
      <span className="btn-connect-plugin-title">以太坊生态（EVM）</span>
      <span className="btn-connect-plugin-sub">MetaMask、Coinbase、WalletConnect 等 · 由插件弹窗选择</span>
    </button>
  );
}

function EvmInjectedButton({ onAfterOpen }: { onAfterOpen: () => void }) {
  const { connect, connectors, isPending } = useConnect();
  return (
    <button
      type="button"
      className="btn-connect-plugin"
      disabled={isPending || connectors.length === 0}
      onClick={() => {
        const injected = connectors.find((c) => c.id === 'injected' || c.type === 'injected');
        const c = injected ?? connectors[0];
        if (c) connect({ connector: c });
        onAfterOpen();
      }}
    >
      <span className="btn-connect-plugin-title">浏览器钱包（EVM）</span>
      <span className="btn-connect-plugin-sub">使用已安装的 MetaMask 等扩展</span>
    </button>
  );
}

function SolanaPluginButton({ onAfterOpen }: { onAfterOpen: () => void }) {
  const { setVisible } = useWalletModal();
  return (
    <button
      type="button"
      className="btn-connect-plugin"
      onClick={() => {
        setVisible(true);
        onAfterOpen();
      }}
    >
      <span className="btn-connect-plugin-title">Solana</span>
      <span className="btn-connect-plugin-sub">Phantom、Solflare 等 · 由官方钱包弹窗选择</span>
    </button>
  );
}

/**
 * 仅提供「EVM / Solana」两个入口，实际选钱包在 Web3Modal / WalletModal 插件弹层内完成。
 */
export function ConnectWalletModal({ open, reason, onClose }: ConnectWalletModalProps) {
  if (!open) return null;

  const after = () => onClose();

  return (
    <div className="modal-backdrop dark connect-wallet-backdrop" role="presentation" onClick={onClose}>
      <div
        className="modal-card dark connect-wallet-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="connect-wallet-title"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 id="connect-wallet-title" className="modal-title">
          连接钱包
        </h2>
        <p className="modal-body subtle">
          {reason || '请选择网络类型；随后在弹出的官方钱包窗口中选择具体钱包并授权。'}
        </p>
        <div className="connect-wallet-plugin-actions">
          {HAS_WC ? <EvmPluginButton onAfterOpen={after} /> : <EvmInjectedButton onAfterOpen={after} />}
          <SolanaPluginButton onAfterOpen={after} />
        </div>
        <div className="modal-actions">
          <button type="button" className="ghost" onClick={onClose}>
            取消
          </button>
        </div>
      </div>
    </div>
  );
}
