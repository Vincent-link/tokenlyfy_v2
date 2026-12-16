import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getChatSessions, type ChatSessionRow } from '../../api/sessions';

export function chatSessionsQueryKey(userId: string | undefined) {
  return ['chat-sessions', userId ?? 'anonymous'] as const;
}

export function useSessionListQuery(
  userId: string | undefined,
  enabled: boolean,
  refreshTick = 0,
  limit = 80,
) {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!enabled || !userId || refreshTick <= 0) return;
    void queryClient.invalidateQueries({ queryKey: chatSessionsQueryKey(userId) });
  }, [enabled, queryClient, refreshTick, userId]);

  return useQuery<ChatSessionRow[]>({
    queryKey: chatSessionsQueryKey(userId),
    enabled: Boolean(enabled && userId),
    staleTime: 20_000,
    queryFn: async ({ signal }) => {
      if (!userId) return [];
      const result = await getChatSessions(userId, limit, signal);
      return result.ok ? result.sessions : [];
    },
  });
}
