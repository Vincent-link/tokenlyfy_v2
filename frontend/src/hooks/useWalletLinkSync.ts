import { useCallback, useEffect, useRef } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import { useEmbeddedWallet } from '../context/EmbeddedWalletContext';
import { notifySessionInvalidated } from '../lib/authSessionPolicy';
import { evaluateWalletLinkSync } from '../lib/walletLinkSyncPolicy';
import {
  addressFromTradingUserId,
  clearWeb3Auth,
  getStoredTradingUserId,
} from '../lib/walletAuthStorage';
import { clearStoredTradingSessionId } from '../lib/tradingUserId';

/**
 * Clear or invalidate a browser-wallet Web3 session on extension disconnect or
 * account switch, while insulating Privy embedded-wallet sessions from extension events.
 */
export function useWalletLinkSync(
  onClear: () => void,
  sessionUserId?: string,
): { syncNow: () => Promise<void> } {
  const { connected, publicKey } = useWallet();
  const embeddedWallet = useEmbeddedWallet();
  const wasConnectedRef = useRef(false);
  const mismatchReportedRef = useRef<string | null>(null);

  const embeddedEnabled = embeddedWallet.enabled;
  const embeddedReady = embeddedWallet.ready;
  const embeddedAuthenticated = embeddedWallet.authenticated;
  const embeddedAddress = embeddedWallet.address;
  const sessionAddress = addressFromTradingUserId(sessionUserId ?? getStoredTradingUserId());

  const handleClear = useCallback(() => {
    clearWeb3Auth();
    clearStoredTradingSessionId();
    onClear();
  }, [onClear]);

  useEffect(() => {
    const decision = evaluateWalletLinkSync({
      sessionAddress,
      browserConnected: connected,
      wasBrowserConnected: wasConnectedRef.current,
      browserAddress: publicKey?.toBase58(),
      embeddedEnabled,
      embeddedReady,
      embeddedAuthenticated,
      embeddedAddress,
    });
    if (decision === 'none' && ((embeddedEnabled && !embeddedReady) || (embeddedAuthenticated && sessionAddress === embeddedAddress))) {
      wasConnectedRef.current = false;
      return;
    }
    if (decision === 'clear_disconnected') {
      handleClear();
    }
    wasConnectedRef.current = connected;
  }, [
    connected,
    embeddedAddress,
    embeddedAuthenticated,
    embeddedEnabled,
    embeddedReady,
    handleClear,
    publicKey,
    sessionAddress,
  ]);

  useEffect(() => {
    const walletAddress = connected && publicKey ? publicKey.toBase58() : undefined;
    if (!walletAddress || !sessionAddress || sessionAddress === walletAddress) {
      mismatchReportedRef.current = null;
      return;
    }
    const decision = evaluateWalletLinkSync({
      sessionAddress,
      browserConnected: connected,
      wasBrowserConnected: false,
      browserAddress: walletAddress,
      embeddedEnabled,
      embeddedReady,
      embeddedAuthenticated,
      embeddedAddress,
    });
    if (decision !== 'invalidate_mismatch') {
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
  }, [
    connected,
    embeddedAddress,
    embeddedAuthenticated,
    embeddedEnabled,
    embeddedReady,
    publicKey,
    sessionAddress,
  ]);

  const syncNow = useCallback(async () => {
    /* 签名登录由 useWeb3Login 完成 */
  }, []);

  return { syncNow };
}
