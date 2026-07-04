export type SolanaCluster = 'mainnet-beta' | 'devnet';

export function getSolanaCluster(): SolanaCluster {
  const raw = (import.meta.env.VITE_SOLANA_CLUSTER as string | undefined)?.trim().toLowerCase();
  if (raw === 'devnet' || raw === 'testnet' || raw === 'test') {
    return 'devnet';
  }
  return 'mainnet-beta';
}

export function isDevnet(): boolean {
  return getSolanaCluster() === 'devnet';
}

export function getDefaultRpcUrl(): string {
  if (isDevnet()) {
    return 'https://api.devnet.solana.com';
  }
  return 'https://api.mainnet-beta.solana.com';
}

export function clusterLabel(): string {
  return isDevnet() ? 'Devnet（测试网）' : 'Mainnet（主网）';
}
