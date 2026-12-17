import { apiGet } from './client';
import type { Locale } from '../i18n';
import type {
  RecommendedPromptsResponse as GeneratedRecommendedPromptsResponse,
} from '../types/api.generated';

export interface RecommendedPrompt {
  id: string;
  text: string;
  category: string;
  chains: string[] | null;
  balance_relevant: boolean;
  personalized?: boolean;
  reason?: string;
}

export interface RecommendedPromptsResponse
  extends Omit<GeneratedRecommendedPromptsResponse, 'prompts' | 'source' | 'cache_hit'> {
  prompts: RecommendedPrompt[];
  source?: 'llm' | 'rules' | 'static' | 'cache';
  cache_hit?: boolean;
  generated_at?: string;
  candidate_count?: number;
  cooldown_relaxed?: boolean;
}

export function getRecommendedPrompts(
  userId?: string,
  options?: { signal?: AbortSignal; locale?: Locale },
): Promise<RecommendedPromptsResponse> {
  const params: Record<string, string> = {};
  if (userId) params.user_id = userId;
  if (options?.locale) params.locale = options.locale;
  return apiGet<RecommendedPromptsResponse>(
    '/prompts/recommended',
    Object.keys(params).length > 0 ? params : undefined,
    userId ? { 'x-user-id': userId } : undefined,
    options,
  );
}
