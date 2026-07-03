import { useCallback, useEffect, useRef } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { postWalletLink } from '../api/wallet';

/**
 * Phantom（Solana）连接变化时 POST /wallet/link，断开时清除本地 user_id。
 */
export function useWalletLinkSync(
  onLinked: (userId: string) => void,
  onClear: () => void,
): { syncNow: () => Promise<void> } {
  const { publicKey, connected } = useWallet();
  const onLinkedRef = useRef(onLinked);
  const onClearRef = useRef(onClear);
  onLinkedRef.current = onLinked;
  onClearRef.current = onClear;

  const syncNow = useCallback(async () => {
    if (connected && publicKey) {
      const res = await postWalletLink([{ chain_id: 'solana', address: publicKey.toBase58() }]);
      if (res.ok && res.user_id) onLinkedRef.current(res.user_id);
    }
  }, [connected, publicKey]);

  useEffect(() => {
    let cancelled = false;
    async function run() {
      if (connected && publicKey) {
        const res = await postWalletLink([{ chain_id: 'solana', address: publicKey.toBase58() }]);
        if (!cancelled && res.ok && res.user_id) onLinkedRef.current(res.user_id);
        return;
      }
      if (!connected) {
        onClearRef.current();
      }
    }
    run();
    return () => {
      cancelled = true;
    };
  }, [connected, publicKey]);

  return { syncNow };
}
