import { apiGet } from './client';

export interface RecommendedPrompt {
  id: string;
  text: string;
  category: string;
  chains: string[] | null;
  balance_relevant: boolean;
  personalized?: boolean;
  reason?: string;
}

export interface RecommendedPromptsResponse {
  ok: boolean;
  user_id?: string | null;
  prompts: RecommendedPrompt[];
  source?: 'llm' | 'rules' | 'static' | 'cache';
  cache_hit?: boolean;
  generated_at?: string;
  candidate_count?: number;
  cooldown_relaxed?: boolean;
}

export function getRecommendedPrompts(
  userId?: string,
  options?: { signal?: AbortSignal },
): Promise<RecommendedPromptsResponse> {
  return apiGet<RecommendedPromptsResponse>(
    '/prompts/recommended',
    userId ? { user_id: userId } : undefined,
    userId ? { 'x-user-id': userId } : undefined,
    options,
  );
}
