import { useWeb3Modal } from '@web3modal/wagmi/react';
import { useAccount, useDisconnect } from 'wagmi';

/** EVM：Web3Modal + wagmi；同步由父级 useWalletLinkSync 在连接变化时 POST /wallet/link */
export function WalletConnect() {
  const { open } = useWeb3Modal();
  const { address, chain, isConnected } = useAccount();
  const { disconnect } = useDisconnect();

  if (!import.meta.env.VITE_WALLETCONNECT_PROJECT_ID) {
    return (
      <div className="wallet-connect">
        <span className="text-muted">请在 .env 中配置 VITE_WALLETCONNECT_PROJECT_ID 以启用 EVM 钱包</span>
      </div>
    );
  }

  return (
    <div className="wallet-connect">
      {isConnected && address ? (
        <div className="connected">
          <span className="address" title={address}>
            {address.slice(0, 6)}...{address.slice(-4)}
          </span>
          <span className="chain">{chain?.name ?? chain?.id}</span>
          <button type="button" onClick={() => disconnect()}>
            断开 EVM
          </button>
        </div>
      ) : (
        <button type="button" onClick={() => open()}>
          连接 EVM
        </button>
      )}
    </div>
  );
}
