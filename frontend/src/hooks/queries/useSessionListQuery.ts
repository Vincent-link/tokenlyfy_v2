import { useQuery } from '@tanstack/react-query';
import { getChatSessions, type ChatSessionRow } from '../../api/sessions';

export function chatSessionsQueryKey(userId: string | undefined, refreshTick = 0) {
  return ['chat-sessions', userId ?? 'anonymous', refreshTick] as const;
}

export function useSessionListQuery(
  userId: string | undefined,
  enabled: boolean,
  refreshTick = 0,
  limit = 80,
) {
  return useQuery<ChatSessionRow[]>({
    queryKey: chatSessionsQueryKey(userId, refreshTick),
    enabled: Boolean(enabled && userId),
    staleTime: 20_000,
    queryFn: async () => {
      if (!userId) return [];
      const result = await getChatSessions(userId, limit);
      return result.ok ? result.sessions : [];
    },
  });
}
