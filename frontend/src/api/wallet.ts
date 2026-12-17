import { apiGet, apiPost } from './client';
import type {
  WalletConnectionPayload,
  WalletLinkRequest,
  WalletLinkResponse as GeneratedWalletLinkResponse,
  WalletNonceRequest,
  WalletNonceResponse as GeneratedWalletNonceResponse,
  WalletSessionResponse as GeneratedWalletSessionResponse,
} from '../types/api.generated';

export type Connection = WalletConnectionPayload;

export interface WalletNonceResponse
  extends Partial<Omit<GeneratedWalletNonceResponse, 'ok' | 'sign_in_input'>> {
  ok: boolean;
  address?: string;
  request_id?: string;
  sign_in_input?: {
    domain?: string;
    address?: string;
    statement?: string;
    uri?: string;
    version?: string;
    chainId?: string;
    nonce?: string;
    issuedAt?: string;
    expirationTime?: string;
  };
  error?: string;
}

export interface WalletLinkResponse
  extends Partial<Omit<GeneratedWalletLinkResponse, 'ok' | 'connections'>> {
  ok: boolean;
  connections?: Connection[];
  synced_at?: string;
  error?: string;
}

export interface WalletSessionResponse
  extends Partial<Omit<GeneratedWalletSessionResponse, 'ok' | 'user_id' | 'address' | 'expires_at'>> {
  ok: boolean;
  user_id?: string;
  address?: string;
  expires_at?: string;
  error?: string;
}

export function getWalletAuthNonce(address: string): Promise<WalletNonceResponse> {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const payload: WalletNonceRequest = { address, origin };
  return apiPost<WalletNonceResponse>('/wallet/auth/nonce', payload);
}

/** Web3 登录：须携带所选 Solana 钱包对 SIWS message 的签名。 */
export function postWalletLinkSigned(
  connections: Connection[],
  message: string,
  signature: string,
  challengeId?: string,
): Promise<WalletLinkResponse> {
  const payload: WalletLinkRequest = {
    connections,
    message,
    signature,
    challenge_id: challengeId,
  };
  return apiPost<WalletLinkResponse>('/wallet/link', payload);
}

export function getWalletAuthSession(): Promise<WalletSessionResponse> {
  return apiGet<WalletSessionResponse>('/wallet/auth/session');
}

export function postWalletAuthLogout(): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>('/wallet/auth/logout', {});
}
