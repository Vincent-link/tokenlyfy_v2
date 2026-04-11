import { apiPost } from './client';

export interface Connection {
  chain_id: string;
  address: string;
}

export interface WalletLinkResponse {
  ok: boolean;
  user_id?: string;
  connections?: Connection[];
  summary?: string;
  synced_at?: string;
  error?: string;
}

/** user_id 由服务端根据 connections 推导；请求体不再传 user_id（避免与旧 anon_* 混淆）。 */
export function postWalletLink(connections: Connection[]): Promise<WalletLinkResponse> {
  return apiPost<WalletLinkResponse>('/wallet/link', { connections });
}
