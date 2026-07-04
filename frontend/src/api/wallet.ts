import { apiGet, apiPost, authHeaders } from './client';

export interface Connection {
  chain_id: string;
  address: string;
}

export interface WalletNonceResponse {
  ok: boolean;
  address?: string;
  nonce?: string;
  message?: string;
  expires_at?: string;
  error?: string;
}

export interface WalletLinkResponse {
  ok: boolean;
  user_id?: string;
  auth_token?: string;
  auth_expires_at?: string;
  connections?: Connection[];
  summary?: string;
  synced_at?: string;
  error?: string;
}

export interface WalletSessionResponse {
  ok: boolean;
  user_id?: string;
  address?: string;
  expires_at?: string;
  error?: string;
}

export function getWalletAuthNonce(address: string): Promise<WalletNonceResponse> {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return apiGet<WalletNonceResponse>('/wallet/auth/nonce', { address, origin });
}

/** Web3 登录：须携带 Phantom 对 message 的签名。 */
export function postWalletLinkSigned(
  connections: Connection[],
  message: string,
  signature: string,
): Promise<WalletLinkResponse> {
  return apiPost<WalletLinkResponse>('/wallet/link', {
    connections,
    message,
    signature,
  });
}

export function getWalletAuthSession(): Promise<WalletSessionResponse> {
  return apiGet<WalletSessionResponse>('/wallet/auth/session', undefined, authHeaders());
}
