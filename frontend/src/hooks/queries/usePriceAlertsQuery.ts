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

export const ALERTS_QUERY_KEY = ['price-alerts'] as const;
export const ALERT_NOTIFICATIONS_QUERY_KEY = ['alert-notifications'] as const;

export function usePriceAlertsQuery(enabled = true) {
  return useQuery<PriceAlert[]>({
    queryKey: ALERTS_QUERY_KEY,
    enabled,
    staleTime: 15_000,
    refetchInterval: enabled ? 30_000 : false,
    queryFn: async () => {
      const result = await listPriceAlerts();
      if (!result.ok) throw new Error('价格提醒加载失败');
      return result.alerts || [];
    },
  });
}

export function useAlertNotificationsQuery(enabled = true) {
  return useQuery<AlertNotification[]>({
    queryKey: ALERT_NOTIFICATIONS_QUERY_KEY,
    enabled,
    staleTime: 15_000,
    refetchInterval: enabled ? 30_000 : false,
    queryFn: async () => {
      const result = await listAlertNotifications(false);
      if (!result.ok) return [];
      return result.notifications || [];
    },
  });
}

export function useUpdatePriceAlertMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ alertId, status }: { alertId: string; status: 'active' | 'paused' }) =>
      updatePriceAlert(alertId, status),
    onSuccess: (result) => {
      queryClient.setQueryData<PriceAlert[]>(ALERTS_QUERY_KEY, (previous) =>
        (previous ?? []).map((item) => (item.id === result.alert.id ? result.alert : item)),
      );
      announceAlertsChanged();
    },
  });
}

export function useCancelPriceAlertMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (alertId: string) => deletePriceAlert(alertId),
    onSuccess: (result) => {
      queryClient.setQueryData<PriceAlert[]>(ALERTS_QUERY_KEY, (previous) =>
        (previous ?? []).map((item) => (item.id === result.alert.id ? result.alert : item)),
      );
      announceAlertsChanged();
    },
  });
}

export function useMarkNotificationReadMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (notificationId: string) => markAlertNotificationRead(notificationId),
    onSuccess: (_data, notificationId) => {
      const readAt = new Date().toISOString();
      queryClient.setQueryData<AlertNotification[]>(ALERT_NOTIFICATIONS_QUERY_KEY, (previous) =>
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
  return useMutation({
    mutationFn: () => markAllAlertNotificationsRead(),
    onSuccess: () => {
      const readAt = new Date().toISOString();
      queryClient.setQueryData<AlertNotification[]>(ALERT_NOTIFICATIONS_QUERY_KEY, (previous) =>
        (previous ?? []).map((item) => ({ ...item, read_at: item.read_at || readAt })),
      );
      announceAlertsChanged();
    },
  });
}
