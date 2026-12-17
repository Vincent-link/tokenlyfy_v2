import { apiDelete, apiGet, apiPost } from './client';
import type {
  MemoryCreateRequest,
  MemoryForgetRequest,
  MemoryListResponse as GeneratedMemoryListResponse,
  MemoryProposalDismissRequest,
} from '../types/api.generated';

export type MemoryNamespace = 'shared' | 'trading' | 'investment';
export type MemoryType =
  | 'preference'
  | 'constraint'
  | 'thesis'
  | 'watchlist'
  | 'decision'
  | 'goal'
  | 'note';

export interface UserMemoryItem {
  id?: string;
  namespace: MemoryNamespace;
  memory_type: MemoryType;
  memory_key: string;
  content: string;
  structured_value?: Record<string, unknown>;
  asset_symbol?: string | null;
  asset_mint?: string | null;
  confidence?: number;
  importance?: number;
  status?: string;
  created_at?: string;
  updated_at?: string;
  expires_at?: string | null;
}

export type MemoryUpdateAction =
  | 'stored'
  | 'proposed'
  | 'listed'
  | 'forgotten'
  | 'cleared'
  | 'rejected';

export interface MemoryUpdatePayload {
  action: MemoryUpdateAction;
  title: string;
  items: UserMemoryItem[];
  count?: number;
  query?: string;
  can_undo?: boolean;
}

export interface MemoryListResponse extends Omit<GeneratedMemoryListResponse, 'memories'> {
  memories: UserMemoryItem[];
  error?: string;
}

export interface MemoryMutationResponse {
  ok: boolean;
  memory?: UserMemoryItem;
  memories?: UserMemoryItem[];
  memory_update?: MemoryUpdatePayload;
  deleted?: boolean;
  forgotten?: number;
  error?: string;
}

export function getMemories(): Promise<MemoryListResponse> {
  return apiGet<MemoryListResponse>('/memory');
}

export function confirmMemoryCandidates(
  candidates: UserMemoryItem[],
  sessionId?: string,
  sourceMessageId?: number,
): Promise<MemoryMutationResponse> {
  const payload: MemoryCreateRequest = {
    candidates: candidates as unknown as Array<Record<string, unknown>>,
    ...(sessionId && { session_id: sessionId }),
    ...(sourceMessageId != null && { source_message_id: sourceMessageId }),
  };
  return apiPost<MemoryMutationResponse>('/memory', payload);
}

export function deleteMemory(memoryId: string): Promise<MemoryMutationResponse> {
  return apiDelete<MemoryMutationResponse>(`/memory/${encodeURIComponent(memoryId)}`);
}

export function forgetMemories(
  memoryIds: string[],
  sessionId?: string,
  sourceMessageId?: number,
): Promise<MemoryMutationResponse> {
  const payload: MemoryForgetRequest = {
    memory_ids: memoryIds,
    ...(sessionId && { session_id: sessionId }),
    ...(sourceMessageId != null && { source_message_id: sourceMessageId }),
  };
  return apiPost<MemoryMutationResponse>('/memory/forget', payload);
}

export function dismissMemoryProposal(
  sessionId: string,
  sourceMessageId: number,
): Promise<MemoryMutationResponse> {
  const payload: MemoryProposalDismissRequest = {
    session_id: sessionId,
    source_message_id: sourceMessageId,
  };
  return apiPost<MemoryMutationResponse>('/memory/proposal-dismiss', payload);
}
