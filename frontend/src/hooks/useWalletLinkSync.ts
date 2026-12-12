import { useCallback, useEffect, useRef } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { notifySessionInvalidated } from '../lib/authSessionPolicy';
import {
  addressFromTradingUserId,
  clearWeb3Auth,
  getStoredTradingUserId,
} from '../lib/walletAuthStorage';
import { clearStoredTradingSessionId } from '../lib/tradingUserId';

/**
 * 当前 Solana 钱包断开时清除 Web3 登录态；不再仅凭公钥自动登录。
 */
export function useWalletLinkSync(onClear: () => void): { syncNow: () => Promise<void> } {
  const { connected, publicKey } = useWallet();
  const wasConnectedRef = useRef(false);
  const mismatchReportedRef = useRef<string | null>(null);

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

  useEffect(() => {
    if (!connected || !publicKey) {
      mismatchReportedRef.current = null;
      return;
    }
    const walletAddress = publicKey.toBase58();
    const sessionAddress = addressFromTradingUserId(getStoredTradingUserId());
    if (!sessionAddress || sessionAddress === walletAddress) {
      mismatchReportedRef.current = null;
      return;
    }
    const mismatchKey = `${sessionAddress}:${walletAddress}`;
    if (mismatchReportedRef.current === mismatchKey) return;
    mismatchReportedRef.current = mismatchKey;
    // Account switching in Phantom must never silently reuse the previous
    // signed-in identity. The provider handles this event by revoking the
    // cookie session, clearing local state and returning to signed login.
    notifySessionInvalidated('/wallet/account-mismatch');
  }, [connected, publicKey]);

  const syncNow = useCallback(async () => {
    /* 签名登录由 useWeb3Login 完成 */
  }, []);

  return { syncNow };
}
