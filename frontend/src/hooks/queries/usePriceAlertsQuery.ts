import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  announceAlertsChanged,
  deletePriceAlert,
  listAlertNotifications,
  listPriceAlerts,
  markAlertNotificationRead,
  markAllAlertNotificationsRead,
  updatePriceAlert,
  type AlertNotification,
  type PriceAlert,
} from '../../api/alerts';
import { useAuthContext } from '../../context/TradingContext';

export const ALERTS_QUERY_KEY = ['price-alerts'] as const;
export const ALERT_NOTIFICATIONS_QUERY_KEY = ['alert-notifications'] as const;

export function priceAlertsQueryKey(userId: string | undefined) {
  return [...ALERTS_QUERY_KEY, userId ?? 'anonymous'] as const;
}

export function alertNotificationsQueryKey(userId: string | undefined) {
  return [...ALERT_NOTIFICATIONS_QUERY_KEY, userId ?? 'anonymous'] as const;
}

export function usePriceAlertsQuery(enabled = true) {
  const { userId } = useAuthContext();
  return useQuery<PriceAlert[]>({
    queryKey: priceAlertsQueryKey(userId),
    enabled: Boolean(enabled && userId),
    staleTime: 15_000,
    refetchInterval: enabled && userId ? 30_000 : false,
    queryFn: async ({ signal }) => {
      const result = await listPriceAlerts(signal);
      if (!result.ok) throw new Error('价格提醒加载失败');
      return result.alerts || [];
    },
  });
}

export function useAlertNotificationsQuery(enabled = true) {
  const { userId } = useAuthContext();
  return useQuery<AlertNotification[]>({
    queryKey: alertNotificationsQueryKey(userId),
    enabled: Boolean(enabled && userId),
    staleTime: 15_000,
    refetchInterval: enabled && userId ? 30_000 : false,
    queryFn: async ({ signal }) => {
      const result = await listAlertNotifications(false, signal);
      if (!result.ok) return [];
      return result.notifications || [];
    },
  });
}

export function useUpdatePriceAlertMutation() {
  const queryClient = useQueryClient();
  const { userId } = useAuthContext();
  return useMutation({
    mutationFn: ({ alertId, status }: { alertId: string; status: 'active' | 'paused' }) =>
      updatePriceAlert(alertId, status),
    onSuccess: (result) => {
      queryClient.setQueryData<PriceAlert[]>(priceAlertsQueryKey(userId), (previous) =>
        (previous ?? []).map((item) => (item.id === result.alert.id ? result.alert : item)),
      );
      announceAlertsChanged();
    },
  });
}

export function useCancelPriceAlertMutation() {
  const queryClient = useQueryClient();
  const { userId } = useAuthContext();
  return useMutation({
    mutationFn: (alertId: string) => deletePriceAlert(alertId),
    onSuccess: (result) => {
      queryClient.setQueryData<PriceAlert[]>(priceAlertsQueryKey(userId), (previous) =>
        (previous ?? []).map((item) => (item.id === result.alert.id ? result.alert : item)),
      );
      announceAlertsChanged();
    },
  });
}

export function useMarkNotificationReadMutation() {
  const queryClient = useQueryClient();
  const { userId } = useAuthContext();
  return useMutation({
    mutationFn: (notificationId: string) => markAlertNotificationRead(notificationId),
    onSuccess: (_data, notificationId) => {
      const readAt = new Date().toISOString();
      queryClient.setQueryData<AlertNotification[]>(
        alertNotificationsQueryKey(userId),
        (previous) =>
          (previous ?? []).map((item) =>
            item.id === notificationId ? { ...item, read_at: item.read_at || readAt } : item,
          ),
      );
      announceAlertsChanged();
    },
  });
}

export function useMarkAllNotificationsReadMutation() {
  const queryClient = useQueryClient();
  const { userId } = useAuthContext();
  return useMutation({
    mutationFn: () => markAllAlertNotificationsRead(),
    onSuccess: () => {
      const readAt = new Date().toISOString();
      queryClient.setQueryData<AlertNotification[]>(
        alertNotificationsQueryKey(userId),
        (previous) =>
          (previous ?? []).map((item) => ({ ...item, read_at: item.read_at || readAt })),
      );
      announceAlertsChanged();
    },
  });
}
