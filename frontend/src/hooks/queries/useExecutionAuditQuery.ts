import { useQuery } from '@tanstack/react-query';
import {
  fetchExecutionAudit,
  fetchExecutionAuditPresets,
  type ExecutionAuditPreset,
  type ExecutionQualityAuditResponse,
} from '../../api/executionAudit';

export const EXECUTION_AUDIT_QUERY_KEY = ['execution-audit'] as const;
export const EXECUTION_AUDIT_FAILED_CODE = 'EXECUTION_AUDIT_FAILED';

export interface ExecutionAuditRequestParams {
  outputMint: string;
  inputMint?: string;
  amount: string;
  scenario?: string | null;
}

export function executionAuditPresetsQueryKey() {
  return [...EXECUTION_AUDIT_QUERY_KEY, 'presets'] as const;
}

export function executionAuditRunQueryKey(params: ExecutionAuditRequestParams | null) {
  return [
    ...EXECUTION_AUDIT_QUERY_KEY,
    'run',
    params?.inputMint ?? '',
    params?.outputMint ?? '',
    params?.amount ?? '',
    params?.scenario ?? null,
  ] as const;
}

export function useExecutionAuditPresetsQuery(fallbackPresets: ExecutionAuditPreset[]) {
  return useQuery<ExecutionAuditPreset[]>({
    queryKey: executionAuditPresetsQueryKey(),
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async ({ signal }) => {
      try {
        const res = await fetchExecutionAuditPresets({ signal });
        if (res.ok && res.presets?.length) {
          return res.presets;
        }
        return fallbackPresets;
      } catch (err) {
        if (signal.aborted) {
          throw err;
        }
        return fallbackPresets;
      }
    },
  });
}

export function useExecutionAuditQuery(params: ExecutionAuditRequestParams | null) {
  return useQuery<ExecutionQualityAuditResponse>({
    queryKey: executionAuditRunQueryKey(params),
    enabled: params !== null,
    staleTime: 30_000,
    retry: false,
    queryFn: async ({ signal }) => {
      if (!params) {
        throw new Error(EXECUTION_AUDIT_FAILED_CODE);
      }
      const res = await fetchExecutionAudit(params, { signal });
      if (!res.ok) {
        throw new Error(res.error || EXECUTION_AUDIT_FAILED_CODE);
      }
      return res;
    },
  });
}
