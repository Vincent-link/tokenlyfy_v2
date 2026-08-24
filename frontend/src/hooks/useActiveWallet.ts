import { useWallet } from '@solana/wallet-adapter-react';

/** 当前 Wallet Standard / Solana 连接（用于展示与充值引导） */
export function useActiveWalletConnection() {
  const { publicKey, connected } = useWallet();

  if (connected && publicKey) {
    return {
      ecosystem: 'solana' as const,
      address: publicKey.toBase58(),
      chainLabel: 'Solana',
    };
  }
  return { ecosystem: null as null, address: null as null, chainLabel: '' };
}
