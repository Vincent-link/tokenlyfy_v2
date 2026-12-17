import { useQuery } from '@tanstack/react-query';
import { ApiRequestAbortedError } from '../../api/client';
import { discoverTokens, searchTokens, type DiscoveryCandidate } from '../../api/swap';
import type { Locale } from '../../i18n';
import {
  tokenSearchResultToCandidate,
  type DiscoveryInterval,
} from '../../lib/discoveryMetrics';
import {
  DISCOVERY_BROWSER_TIMEOUT_MS,
  friendlyDiscoveryError,
} from '../../lib/discoveryRequestPolicy';
import { createTimedAbortController } from '../../lib/timedAbortController';

export type DiscoveryCategory = 'toporganicscore' | 'toptraded' | 'toptrending';

export class DiscoveryQueryError extends Error {
  readonly rawCause: unknown;
  readonly didTimeout: boolean;

  constructor(rawCause: unknown, didTimeout = false, locale: Locale = 'zh') {
    super(friendlyDiscoveryError(rawCause, didTimeout, locale), { cause: rawCause });
    this.name = 'DiscoveryQueryError';
    this.rawCause = rawCause;
    this.didTimeout = didTimeout;
  }
}

export interface DiscoveryFeedResult {
  candidates: DiscoveryCandidate[];
  stale: boolean;
  cached: boolean;
  cachedAt: string | null;
}

async function runWithTimedAbort<T>(
  parentSignal: AbortSignal,
  fn: (signal: AbortSignal) => Promise<T>,
  locale: Locale,
): Promise<T> {
  if (parentSignal.aborted) {
    throw parentSignal.reason ?? new ApiRequestAbortedError('manual');
  }
  const request = createTimedAbortController(DISCOVERY_BROWSER_TIMEOUT_MS);
  const onParentAbort = () => {
    if (!request.controller.signal.aborted) {
      request.controller.abort(new ApiRequestAbortedError('manual'));
    }
  };
  parentSignal.addEventListener('abort', onParentAbort, { once: true });
  try {
    return await fn(request.controller.signal);
  } catch (reason) {
    if (parentSignal.aborted) throw reason;
    throw new DiscoveryQueryError(reason, request.didTimeout(), locale);
  } finally {
    parentSignal.removeEventListener('abort', onParentAbort);
    request.clear();
  }
}

export function useAssetDiscoveryQuery(
  category: DiscoveryCategory,
  interval: DiscoveryInterval = '1h',
  limit = 16,
  locale: Locale = 'zh',
) {
  return useQuery<DiscoveryFeedResult>({
    queryKey: ['asset-discovery', category, interval, limit],
    staleTime: 45_000,
    retry: false,
    queryFn: ({ signal }) =>
      runWithTimedAbort(
        signal,
        async (requestSignal) => {
          const result = await discoverTokens(category, interval, limit, {
            signal: requestSignal,
          });
          if (!result.ok) {
            throw new Error(result.error || '候选资产加载失败');
          }
          return {
            candidates: result.candidates || [],
            stale: Boolean(result.stale),
            cached: Boolean(result.cached),
            cachedAt: result.cached_at ?? null,
          };
        },
        locale,
      ),
  });
}

export function useTokenSearchQuery(
  query: string,
  limit = 12,
  locale: Locale = 'zh',
) {
  const trimmed = query.trim();
  return useQuery<DiscoveryCandidate[]>({
    queryKey: ['asset-discovery', 'search', trimmed, limit],
    enabled: trimmed.length > 0,
    staleTime: 30_000,
    retry: false,
    queryFn: ({ signal }) =>
      runWithTimedAbort(
        signal,
        async (requestSignal) => {
          const result = await searchTokens(trimmed, limit, { signal: requestSignal });
          if (!result.ok) {
            throw new Error(result.error || '代币搜索失败');
          }
          return (result.tokens || []).map(tokenSearchResultToCandidate);
        },
        locale,
      ),
  });
}
