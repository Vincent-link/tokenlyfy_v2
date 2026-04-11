import { type ReactNode, useMemo } from 'react';
import { ConnectionProvider, WalletProvider } from '@solana/wallet-adapter-react';
import { WalletModal, WalletModalProvider } from '@solana/wallet-adapter-react-ui';
import { SolanaWalletModalGuard } from '../components/SolanaWalletModalGuard';
import { PhantomWalletAdapter, SolflareWalletAdapter } from '@solana/wallet-adapter-wallets';
import { clusterApiUrl } from '@solana/web3.js';

import '@solana/wallet-adapter-react-ui/styles.css';

const endpoint =
  (import.meta.env.VITE_SOLANA_RPC_URL as string | undefined)?.trim() || clusterApiUrl('mainnet-beta');

export function SolanaProviders({ children }: { children: ReactNode }) {
  const wallets = useMemo(() => [new PhantomWalletAdapter(), new SolflareWalletAdapter()], []);
  return (
    <ConnectionProvider endpoint={endpoint}>
      <WalletProvider wallets={wallets} autoConnect={false}>
        <WalletModalProvider>
          <SolanaWalletModalGuard />
          {children}
          <WalletModal />
        </WalletModalProvider>
      </WalletProvider>
    </ConnectionProvider>
  );
}
