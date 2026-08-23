import { useCallback, useState } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import bs58 from 'bs58';
import {
  getWalletAuthNonce,
  postWalletLinkSigned,
  type WalletNonceResponse,
} from '../api/wallet';
import { setStoredAuthToken, setStoredTradingUserId } from '../lib/walletAuthStorage';
import {
  walletLoginErrorMessage,
  withCleanTimeout,
  type WalletLoginPhase,
} from '../lib/walletLoginFlow';
import { useSolanaWalletConnect } from './useSolanaWalletConnect';

const SIGN_TIMEOUT_MS = 30_000;
const LOCAL_DEV_SIGNATURE = '__local_dev_bypass__';

type WalletSignInInput = NonNullable<WalletNonceResponse['sign_in_input']>;
interface WalletSignInOutput {
  account: { address: string };
  signedMessage: Uint8Array;
  signature: Uint8Array;
}

function shouldUseLocalDevAuthBypass(): boolean {
  if (!import.meta.env.DEV || typeof window === 'undefined') return false;
  const enabled = String(import.meta.env.VITE_DEV_AUTH_BYPASS_SIGNATURE ?? '').toLowerCase();
  if (!['1', 'true', 'yes'].includes(enabled)) return false;
  return window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';
}

export interface Web3LoginResult {
  userId: string;
  authToken?: string;
}

/**
 * Strict SIWS login via the selected Wallet Adapter / Wallet Standard adapter.
 */
export function useWeb3Login() {
  const walletContext = useWallet();
  const walletConnect = useSolanaWalletConnect();
  const [signingIn, setSigningIn] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  const loginWithSignature = useCallback(async (requestedWalletName?: string): Promise<Web3LoginResult | null> => {
    setLoginError(null);
    setSigningIn(false);
    let phase: WalletLoginPhase = 'connect';
    try {
      const connected = await walletConnect.connectWallet(requestedWalletName);
      phase = 'sign';
      setSigningIn(true);
      const address = connected.address;
      const selected = walletContext.wallets.find(
        ({ adapter }) => adapter.name === connected.walletName,
      );
      const adapter = selected?.adapter;
      if (!adapter) throw new Error('无法读取已选择的钱包适配器');

      if (shouldUseLocalDevAuthBypass()) {
        const linkRes = await postWalletLinkSigned(
          [{ chain_id: 'solana', address }],
          'local-dev-auth-bypass',
          LOCAL_DEV_SIGNATURE,
          undefined,
        );
        if (!linkRes.ok || !linkRes.user_id) {
          throw new Error(linkRes.error || '本地开发登录失败');
        }
        if (linkRes.auth_token) setStoredAuthToken(linkRes.auth_token);
        setStoredTradingUserId(linkRes.user_id);
        return { userId: linkRes.user_id, authToken: linkRes.auth_token };
      }

      const nonceRes = await getWalletAuthNonce(address);
      if (!nonceRes.ok || !nonceRes.message) {
        throw new Error(nonceRes.error || '获取登录 nonce 失败');
      }

      const messageBytes = new TextEncoder().encode(nonceRes.message);
      let signatureBytes: Uint8Array;
      let signedMessage = nonceRes.message;
      const signInFn = 'signIn' in adapter
        ? (adapter as { signIn?: (input?: WalletSignInInput) => Promise<WalletSignInOutput> }).signIn
        : undefined;
      const signMessageFn = 'signMessage' in adapter
        ? (adapter as { signMessage?: (message: Uint8Array) => Promise<Uint8Array> }).signMessage
        : undefined;

      if (signInFn && nonceRes.sign_in_input) {
        const output = await withCleanTimeout(
          signInFn.call(adapter, nonceRes.sign_in_input),
          SIGN_TIMEOUT_MS,
          `${connected.walletName} 签名窗口超时，请关闭弹窗后重试`,
        );
        if (output.account.address !== address) {
          throw new Error('签名账户与连接账户不一致，请重新选择钱包账户');
        }
        signedMessage = new TextDecoder().decode(output.signedMessage);
        signatureBytes = output.signature;
      } else if (signMessageFn) {
        signatureBytes = await withCleanTimeout(
          signMessageFn.call(adapter, messageBytes),
          SIGN_TIMEOUT_MS,
          `${connected.walletName} 签名窗口超时，请关闭弹窗后重试`,
        );
      } else {
        if (!walletContext.signMessage) {
          throw new Error(`当前 ${connected.walletName} 不支持消息签名`);
        }
        signatureBytes = await withCleanTimeout(
          walletContext.signMessage(messageBytes),
          SIGN_TIMEOUT_MS,
          `${connected.walletName} 签名窗口超时，请关闭弹窗后重试`,
        );
      }
      const signature = bs58.encode(signatureBytes);

      phase = 'verify';
      const linkRes = await postWalletLinkSigned(
        [{ chain_id: 'solana', address }],
        signedMessage,
        signature,
        nonceRes.challenge_id,
      );
      if (!linkRes.ok || !linkRes.user_id) {
        throw new Error(linkRes.error || '签名登录失败');
      }

      if (linkRes.auth_token) setStoredAuthToken(linkRes.auth_token);
      setStoredTradingUserId(linkRes.user_id);
      return { userId: linkRes.user_id, authToken: linkRes.auth_token };
    } catch (e) {
      setLoginError(walletLoginErrorMessage(e, phase, requestedWalletName));
      return null;
    } finally {
      setSigningIn(false);
    }
  }, [walletConnect, walletContext]);

  const clearLoginError = useCallback(() => setLoginError(null), []);

  return {
    loginWithSignature,
    signingIn,
    connectingWallet: walletConnect.connecting,
    connectingWalletName: walletConnect.connectingName,
    availableWallets: walletConnect.availableWallets,
    loginError,
    clearLoginError,
  };
}
