import { useCallback, useEffect, useRef } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { clearStoredTradingSessionId, clearWeb3Auth } from '../lib/tradingUserId';

/**
 * Phantom 断开时清除 Web3 登录态；不再仅凭公钥自动 POST /wallet/link。
 */
export function useWalletLinkSync(onClear: () => void): { syncNow: () => Promise<void> } {
  const { connected } = useWallet();
  const wasConnectedRef = useRef(false);

  const handleClear = useCallback(() => {
    clearWeb3Auth();
    clearStoredTradingSessionId();
    onClear();
  }, [onClear]);

  useEffect(() => {
    if (wasConnectedRef.current && !connected) {
      handleClear();
    }
    wasConnectedRef.current = connected;
  }, [connected, handleClear]);

  const syncNow = useCallback(async () => {
    /* 签名登录由 useWeb3Login 完成 */
  }, []);

  return { syncNow };
}
