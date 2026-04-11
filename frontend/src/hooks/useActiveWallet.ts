import { useAccount } from 'wagmi';
import { useWallet } from '@solana/wallet-adapter-react';

/** 与 UnifiedWalletBar / useWalletLinkSync 一致：EVM 优先，否则 Solana */
export function useActiveWalletConnection() {
  const { address, chain, isConnected } = useAccount();
  const { publicKey, connected } = useWallet();

  if (isConnected && address) {
    return {
      ecosystem: 'evm' as const,
      address,
      chainLabel: chain?.name ?? 'EVM',
    };
  }
  if (connected && publicKey) {
    return {
      ecosystem: 'solana' as const,
      address: publicKey.toBase58(),
      chainLabel: 'Solana',
    };
  }
  return { ecosystem: null as null, address: null as null, chainLabel: '' };
}
