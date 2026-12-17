export type WalletLinkSyncDecision = 'none' | 'clear_disconnected' | 'invalidate_mismatch';

export interface WalletLinkSyncInput {
  sessionAddress: string | undefined;
  browserConnected: boolean;
  wasBrowserConnected: boolean;
  browserAddress: string | undefined;
  embeddedEnabled: boolean;
  embeddedReady: boolean;
  embeddedAuthenticated: boolean;
  embeddedAddress: string | null | undefined;
}

/**
 * Decide whether a browser Wallet Standard event should affect the signed session.
 * Privy embedded wallet sessions must remain immune to extension autoConnect,
 * disconnects, or account switches, and must wait while Privy SDK hydrates.
 */
export function evaluateWalletLinkSync(input: WalletLinkSyncInput): WalletLinkSyncDecision {
  const embeddedAddr =
    input.embeddedAuthenticated && input.embeddedAddress ? input.embeddedAddress : undefined;

  if (input.sessionAddress && embeddedAddr && input.sessionAddress === embeddedAddr) {
    return 'none';
  }
  if (input.sessionAddress && input.embeddedEnabled && !input.embeddedReady) {
    return 'none';
  }
  if (input.wasBrowserConnected && !input.browserConnected) {
    return 'clear_disconnected';
  }
  if (
    input.browserConnected &&
    input.browserAddress &&
    input.sessionAddress &&
    input.sessionAddress !== input.browserAddress
  ) {
    return 'invalidate_mismatch';
  }
  return 'none';
}
