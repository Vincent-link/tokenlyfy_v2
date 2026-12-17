import { type ReactNode, useMemo } from 'react';
import { ConnectionProvider, WalletProvider } from '@solana/wallet-adapter-react';
import { EmbeddedWalletProvider } from '../context/EmbeddedWalletContext';
import { getDefaultRpcUrl } from '../lib/solanaCluster';

const endpoint =
  (import.meta.env.VITE_SOLANA_RPC_URL as string | undefined)?.trim() || getDefaultRpcUrl();

export function SolanaProviders({ children }: { children: ReactNode }) {
  // Phantom、Backpack 等现代钱包由 Wallet Standard 自动发现；不要重复注册 legacy adapter。
  const wallets = useMemo(() => [], []);
  return (
    <EmbeddedWalletProvider>
      <ConnectionProvider endpoint={endpoint}>
        <WalletProvider wallets={wallets} autoConnect>
          {children}
        </WalletProvider>
      </ConnectionProvider>
    </EmbeddedWalletProvider>
  );
}
