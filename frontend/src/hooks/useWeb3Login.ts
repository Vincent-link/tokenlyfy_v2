import { useCallback, useState } from 'react';
import { useWallet } from '@solana/wallet-adapter-react';
import bs58 from 'bs58';
import { getWalletAuthNonce, postWalletLinkSigned } from '../api/wallet';
import { setStoredAuthToken, setStoredTradingUserId } from '../lib/walletAuthStorage';
import { getPhantomProvider } from '../lib/phantomEnv';
import { usePhantomConnect } from './usePhantomConnect';

const CONNECT_WAIT_MS = 400;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function resolveAddress(): string | null {
  const provider = getPhantomProvider();
  return provider?.publicKey?.toBase58() ?? null;
}

export interface Web3LoginResult {
  userId: string;
  authToken: string;
}

/**
 * 严格 Web3 登录：连接 Phantom → 获取 nonce → 签名 → POST /wallet/link 校验。
 */
export function useWeb3Login() {
  const { publicKey, connected, signMessage } = useWallet();
  const { connectPhantom, connecting: connectingWallet } = usePhantomConnect();
  const [signingIn, setSigningIn] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  const loginWithSignature = useCallback(async (): Promise<Web3LoginResult | null> => {
    setLoginError(null);
    setSigningIn(true);
    try {
      let address = resolveAddress();
      if (!connected || !address) {
        await connectPhantom();
        await sleep(CONNECT_WAIT_MS);
        address = resolveAddress();
      }
      if (!address) {
        throw new Error('请先连接 Phantom 钱包');
      }
      if (!signMessage) {
        throw new Error('当前钱包不支持签名，请解锁 Phantom 后重试');
      }

      const nonceRes = await getWalletAuthNonce(address);
      if (!nonceRes.ok || !nonceRes.message) {
        throw new Error(nonceRes.error || '获取登录 nonce 失败');
      }

      const messageBytes = new TextEncoder().encode(nonceRes.message);
      const signatureBytes = await signMessage(messageBytes);
      const signature = bs58.encode(signatureBytes);

      const linkRes = await postWalletLinkSigned(
        [{ chain_id: 'solana', address }],
        nonceRes.message,
        signature,
      );
      if (!linkRes.ok || !linkRes.user_id || !linkRes.auth_token) {
        throw new Error(linkRes.error || '签名登录失败');
      }

      setStoredAuthToken(linkRes.auth_token);
      setStoredTradingUserId(linkRes.user_id);
      return { userId: linkRes.user_id, authToken: linkRes.auth_token };
    } catch (e) {
      const msg = e instanceof Error ? e.message : '签名登录失败';
      if (/reject|denied|cancel/i.test(msg)) {
        setLoginError('你已取消签名，需完成签名才能登录');
      } else {
        setLoginError(msg);
      }
      return null;
    } finally {
      setSigningIn(false);
    }
  }, [connected, publicKey, signMessage, connectPhantom]);

  const clearLoginError = useCallback(() => setLoginError(null), []);

  return {
    loginWithSignature,
    signingIn,
    connectingWallet,
    loginError,
    clearLoginError,
  };
}
