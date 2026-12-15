import { useQuery } from '@tanstack/react-query';
import { discoverTokens, type DiscoveryCandidate } from '../../api/swap';
import {
  DISCOVERY_BROWSER_TIMEOUT_MS,
  friendlyDiscoveryError,
} from '../../lib/discoveryRequestPolicy';
import { createTimedAbortController } from '../../lib/timedAbortController';

export type DiscoveryCategory = 'toporganicscore' | 'toptraded' | 'toptrending';

export function useAssetDiscoveryQuery(category: DiscoveryCategory, limit = 12) {
  return useQuery<DiscoveryCandidate[]>({
    queryKey: ['asset-discovery', category, limit],
    staleTime: 60_000,
    retry: false,
    queryFn: async ({ signal }) => {
      const request = createTimedAbortController(DISCOVERY_BROWSER_TIMEOUT_MS);
      const onParentAbort = () => request.controller.abort();
      signal.addEventListener('abort', onParentAbort, { once: true });
      try {
        const result = await discoverTokens(category, '1h', limit, {
          signal: request.controller.signal,
        });
        if (!result.ok) {
          throw new Error(result.error || '候选资产加载失败');
        }
        return result.candidates || [];
      } catch (reason) {
        if (signal.aborted) throw reason;
        throw new Error(friendlyDiscoveryError(reason, request.didTimeout()), {
          cause: reason,
        });
      } finally {
        signal.removeEventListener('abort', onParentAbort);
        request.clear();
      }
    },
  });
}
