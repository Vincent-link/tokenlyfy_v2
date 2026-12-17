import { type ReactNode, useMemo } from 'react';
import { ConnectionProvider, WalletProvider } from '@solana/wallet-adapter-react';
import { EmbeddedWalletProvider } from '../context/EmbeddedWalletContext';
import { getFrontendRpcUrl } from '../lib/solanaCluster';

export function SolanaProviders({ children }: { children: ReactNode }) {
  // Phantom、Backpack 等现代钱包由 Wallet Standard 自动发现；不要重复注册 legacy adapter。
  const wallets = useMemo(() => [], []);
  const endpoint = useMemo(() => getFrontendRpcUrl(), []);
  const connectionConfig = useMemo(
    () => ({
      commitment: 'confirmed' as const,
      fetch: (input: RequestInfo | URL, init?: RequestInit) =>
        globalThis.fetch(input, { ...init, credentials: 'include' }),
    }),
    [],
  );
  return (
    <EmbeddedWalletProvider>
      <ConnectionProvider endpoint={endpoint} config={connectionConfig}>
        <WalletProvider wallets={wallets} autoConnect>
          {children}
        </WalletProvider>
      </ConnectionProvider>
    </EmbeddedWalletProvider>
  );
}
