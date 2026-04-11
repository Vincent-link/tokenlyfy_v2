import { apiGet } from './client';

export interface RecommendedPrompt {
  id: string;
  text: string;
  category: string;
  chains: string[] | null;
  balance_relevant: boolean;
}

export interface RecommendedPromptsResponse {
  ok: boolean;
  user_id?: string | null;
  prompts: RecommendedPrompt[];
}

export function getRecommendedPrompts(userId?: string): Promise<RecommendedPromptsResponse> {
  return apiGet<RecommendedPromptsResponse>(
    '/prompts/recommended',
    userId ? { user_id: userId } : undefined,
    userId ? { 'x-user-id': userId } : undefined,
  );
}
