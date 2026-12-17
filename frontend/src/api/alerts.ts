import { apiDelete, apiGet, apiPatch, apiPost } from './client';
import type {
  PriceAlertCreateRequest,
  PriceAlertListResponse as GeneratedPriceAlertListResponse,
  PriceAlertUpdateRequest,
} from '../types/api.generated';

export type PriceAlertDirection = 'below' | 'above';
export type PriceAlertStatus = 'active' | 'paused' | 'triggered' | 'cancelled' | 'expired';

export interface PriceAlertDraft {
  action: 'price_alert';
  chain: 'solana';
  symbol: string;
  mint: string;
  direction: PriceAlertDirection;
  threshold_usd: number;
  one_shot?: boolean;
}

export interface PriceAlert extends Omit<PriceAlertDraft, 'action' | 'one_shot'> {
  id: string;
  user_id: string;
  status: PriceAlertStatus;
  one_shot: number;
  last_price_usd?: number | null;
  consecutive_hits: number;
  created_at: string;
  updated_at: string;
  expires_at?: string | null;
  triggered_at?: string | null;
}

export interface AlertNotification {
  id: string;
  alert_id: string;
  title: string;
  body: string;
  payload?: Record<string, unknown>;
  created_at: string;
  read_at?: string | null;
}

export const ALERTS_CHANGED_EVENT = 'noa:alerts-changed';

export function announceAlertsChanged() {
  window.dispatchEvent(new Event(ALERTS_CHANGED_EVENT));
}

export interface PriceAlertListResponse extends Omit<GeneratedPriceAlertListResponse, 'alerts'> {
  alerts: PriceAlert[];
}

export function createPriceAlert(draft: PriceAlertDraft) {
  const payload: PriceAlertCreateRequest = draft;
  return apiPost<{ ok: boolean; alert: PriceAlert; current_price_usd?: number; existing?: boolean }>(
    '/alerts',
    payload,
  );
}

export function listPriceAlerts(signal?: AbortSignal) {
  return apiGet<PriceAlertListResponse>('/alerts', undefined, undefined, { signal });
}

export function updatePriceAlert(id: string, status: 'active' | 'paused') {
  const payload: PriceAlertUpdateRequest = { status };
  return apiPatch<{ ok: boolean; alert: PriceAlert }>(`/alerts/${encodeURIComponent(id)}`, payload);
}

export function deletePriceAlert(id: string) {
  return apiDelete<{ ok: boolean; alert: PriceAlert }>(`/alerts/${encodeURIComponent(id)}`);
}

export function listAlertNotifications(unreadOnly = false, signal?: AbortSignal) {
  return apiGet<{ ok: boolean; notifications: AlertNotification[] }>(
    '/alerts/notifications',
    { unread_only: unreadOnly ? 1 : 0 },
    undefined,
    { signal },
  );
}

export function markAlertNotificationRead(id: string) {
  return apiPost<{ ok: boolean }>(`/alerts/notifications/${encodeURIComponent(id)}/read`, {});
}

export function markAllAlertNotificationsRead() {
  return apiPost<{ ok: boolean; updated: number }>('/alerts/notifications/read-all', {});
}

function urlBase64ToUint8Array(value: string): Uint8Array<ArrayBuffer> {
  const padding = '='.repeat((4 - (value.length % 4)) % 4);
  const base64 = (value + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = window.atob(base64);
  return Uint8Array.from(raw, (char) => char.charCodeAt(0)) as Uint8Array<ArrayBuffer>;
}

export async function enablePriceAlertPush(): Promise<void> {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
    throw new Error('当前浏览器不支持后台通知');
  }
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') throw new Error('浏览器通知权限未开启');
  const config = await apiGet<{ ok: boolean; available: boolean; public_key?: string | null }>(
    '/alerts/push/config',
  );
  if (!config.available || !config.public_key) throw new Error('服务端 Push 尚未配置');
  const registration = await navigator.serviceWorker.ready;
  const existing = await registration.pushManager.getSubscription();
  const subscription = existing || await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(config.public_key),
  });
  await apiPost('/alerts/push/subscriptions', subscription.toJSON());
}
