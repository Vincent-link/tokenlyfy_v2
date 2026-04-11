import { useCallback, useEffect, useRef } from 'react';
import { useAccount } from 'wagmi';
import { useWallet } from '@solana/wallet-adapter-react';
import { postWalletLink } from '../api/wallet';
import { chainIdToCaip2 } from '../config/chains';

/**
 * EVM 优先于 Solana（双端同时连接时）；两端均断开时 onClear。
 * 返回 syncNow 供资产页进入时主动 POST /wallet/link。
 */
export function useWalletLinkSync(
  onLinked: (userId: string) => void,
  onClear: () => void,
): { syncNow: () => Promise<void> } {
  const { address, chain, isConnected } = useAccount();
  const { publicKey, connected } = useWallet();
  const onLinkedRef = useRef(onLinked);
  const onClearRef = useRef(onClear);
  onLinkedRef.current = onLinked;
  onClearRef.current = onClear;

  const syncNow = useCallback(async () => {
    if (isConnected && address && chain) {
      const res = await postWalletLink([{ chain_id: chainIdToCaip2(chain.id), address }]);
      if (res.ok && res.user_id) onLinkedRef.current(res.user_id);
      return;
    }
    if (connected && publicKey) {
      const res = await postWalletLink([{ chain_id: 'solana', address: publicKey.toBase58() }]);
      if (res.ok && res.user_id) onLinkedRef.current(res.user_id);
    }
  }, [isConnected, address, chain, connected, publicKey]);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      if (isConnected && address && chain) {
        const res = await postWalletLink([{ chain_id: chainIdToCaip2(chain.id), address }]);
        if (!cancelled && res.ok && res.user_id) onLinkedRef.current(res.user_id);
        return;
      }
      if (connected && publicKey) {
        const res = await postWalletLink([{ chain_id: 'solana', address: publicKey.toBase58() }]);
        if (!cancelled && res.ok && res.user_id) onLinkedRef.current(res.user_id);
        return;
      }
      if (!isConnected && !connected) {
        onClearRef.current();
      }
    }
    run();
    return () => {
      cancelled = true;
    };
  }, [isConnected, address, chain?.id, connected, publicKey]);

  return { syncNow };
}
