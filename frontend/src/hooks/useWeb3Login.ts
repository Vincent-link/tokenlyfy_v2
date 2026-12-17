import { useCallback, useState } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import bs58 from 'bs58';
import {
  getWalletAuthNonce,
  postWalletLinkSigned,
  type WalletNonceResponse,
} from '../api/wallet';
import { setStoredTradingUserId } from '../lib/walletAuthStorage';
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
}

/** Signer interface compatible with embedded wallets (e.g. Privy / Turnkey). */
export interface ExternalSolanaSigner {
  address: string;
  walletName: string;
  signMessage: (message: Uint8Array) => Promise<Uint8Array>;
}

/**
 * Strict SIWS login via Wallet Standard adapters or an external embedded-wallet signer.
 */
export function useWeb3Login() {
  const walletContext = useWallet();
  const walletConnect = useSolanaWalletConnect();
  const [signingIn, setSigningIn] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  const completeSiwsChallenge = useCallback(
    async (
      address: string,
      walletName: string,
      signChallenge: (
        message: string,
        messageBytes: Uint8Array,
        signInInput?: WalletSignInInput,
      ) => Promise<{ signedMessage: string; signatureBytes: Uint8Array }>,
      onPhase: (phase: WalletLoginPhase) => void,
    ): Promise<Web3LoginResult> => {
      if (shouldUseLocalDevAuthBypass()) {
        onPhase('verify');
        const linkRes = await postWalletLinkSigned(
          [{ chain_id: 'solana', address }],
          'local-dev-auth-bypass',
          LOCAL_DEV_SIGNATURE,
          undefined,
        );
        if (!linkRes.ok || !linkRes.user_id) {
          throw new Error(linkRes.error || '本地开发登录失败');
        }
        setStoredTradingUserId(linkRes.user_id);
        return { userId: linkRes.user_id };
      }

      const nonceRes = await getWalletAuthNonce(address);
      if (!nonceRes.ok || !nonceRes.message) {
        throw new Error(nonceRes.error || '获取登录 nonce 失败');
      }

      onPhase('sign');
      const messageBytes = new TextEncoder().encode(nonceRes.message);
      const { signedMessage, signatureBytes } = await withCleanTimeout(
        signChallenge(nonceRes.message, messageBytes, nonceRes.sign_in_input),
        SIGN_TIMEOUT_MS,
        `${walletName} 签名窗口超时，请关闭弹窗后重试`,
      );
      const signature = bs58.encode(signatureBytes);

      onPhase('verify');
      const linkRes = await postWalletLinkSigned(
        [{ chain_id: 'solana', address }],
        signedMessage,
        signature,
        nonceRes.challenge_id,
      );
      if (!linkRes.ok || !linkRes.user_id) {
        throw new Error(linkRes.error || '签名登录失败');
      }

      setStoredTradingUserId(linkRes.user_id);
      return { userId: linkRes.user_id };
    },
    [],
  );

  const loginWithSignature = useCallback(async (requestedWalletName?: string): Promise<Web3LoginResult | null> => {
    setLoginError(null);
    setSigningIn(false);
    let phase: WalletLoginPhase = 'connect';
    try {
      const connected = await walletConnect.connectWallet(requestedWalletName);
      phase = 'challenge';
      setSigningIn(true);
      const address = connected.address;
      const adapter = connected.adapter ?? walletContext.wallets.find(
        ({ adapter: candidate }) => candidate.name === connected.walletName,
      )?.adapter;
      if (!adapter) throw new Error('无法读取已选择的钱包适配器');

      const signInFn = 'signIn' in adapter
        ? (adapter as { signIn?: (input?: WalletSignInInput) => Promise<WalletSignInOutput> }).signIn
        : undefined;
      const signMessageFn = 'signMessage' in adapter
        ? (adapter as { signMessage?: (message: Uint8Array) => Promise<Uint8Array> }).signMessage
        : undefined;

      return await completeSiwsChallenge(
        address,
        connected.walletName,
        async (message, messageBytes, signInInput) => {
          if (signInFn && signInInput) {
            const output = await signInFn.call(adapter, signInInput);
            if (output.account.address !== address) {
              throw new Error('签名账户与连接账户不一致，请重新选择钱包账户');
            }
            return {
              signedMessage: new TextDecoder().decode(output.signedMessage),
              signatureBytes: output.signature,
            };
          }
          if (signMessageFn) {
            return {
              signedMessage: message,
              signatureBytes: await signMessageFn.call(adapter, messageBytes),
            };
          }
          if (!walletContext.signMessage) {
            throw new Error(`当前 ${connected.walletName} 不支持消息签名`);
          }
          return {
            signedMessage: message,
            signatureBytes: await walletContext.signMessage(messageBytes),
          };
        },
        (nextPhase) => {
          phase = nextPhase;
        },
      );
    } catch (e) {
      setLoginError(walletLoginErrorMessage(e, phase, requestedWalletName));
      return null;
    } finally {
      setSigningIn(false);
    }
  }, [completeSiwsChallenge, walletConnect, walletContext]);

  const loginWithExternalSigner = useCallback(async (signer: ExternalSolanaSigner): Promise<Web3LoginResult | null> => {
    setLoginError(null);
    setSigningIn(true);
    let phase: WalletLoginPhase = 'challenge';
    try {
      return await completeSiwsChallenge(
        signer.address,
        signer.walletName,
        async (message, messageBytes) => ({
          signedMessage: message,
          signatureBytes: await signer.signMessage(messageBytes),
        }),
        (nextPhase) => {
          phase = nextPhase;
        },
      );
    } catch (e) {
      setLoginError(walletLoginErrorMessage(e, phase, signer.walletName));
      return null;
    } finally {
      setSigningIn(false);
    }
  }, [completeSiwsChallenge]);

  const clearLoginError = useCallback(() => setLoginError(null), []);

  return {
    loginWithSignature,
    loginWithExternalSigner,
    signingIn,
    connectingWallet: walletConnect.connecting,
    connectingWalletName: walletConnect.connectingName,
    availableWallets: walletConnect.availableWallets,
    loginError,
    clearLoginError,
  };
}
