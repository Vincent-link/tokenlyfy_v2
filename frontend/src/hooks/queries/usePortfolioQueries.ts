import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { getCostBasisItems, saveCostBasis, type CostBasisItem } from '../../api/portfolio';
import { useAuthContext } from '../../context/TradingContext';

export const COST_BASIS_QUERY_KEY = ['wallet-cost-basis'] as const;

export function costBasisQueryKey(userId: string | undefined) {
  return [...COST_BASIS_QUERY_KEY, userId ?? 'anonymous'] as const;
}

export function useCostBasisQuery(enabled: boolean) {
  const { userId } = useAuthContext();
  return useQuery<CostBasisItem[]>({
    queryKey: costBasisQueryKey(userId),
    enabled: Boolean(enabled && userId),
    staleTime: 30_000,
    queryFn: async ({ signal }) => {
      const result = await getCostBasisItems(signal);
      return result.items;
    },
  });
}

export function useSaveCostBasisMutation() {
  const queryClient = useQueryClient();
  const { userId } = useAuthContext();
  return useMutation({
    mutationFn: (item: { signature: string; mint: string; cost_usd: string | null; note: string }) =>
      saveCostBasis(item),
    onSuccess: (_data, variables) => {
      const targetKey = `${variables.signature}:${variables.mint}`;
      queryClient.setQueryData<CostBasisItem[]>(costBasisQueryKey(userId), (previous) =>
        previous?.map((row) =>
          `${row.signature}:${row.mint}` === targetKey
            ? {
                ...row,
                cost_usd: variables.cost_usd,
                note: variables.cost_usd === null ? '' : variables.note,
              }
            : row,
        ),
      );
    },
  });
}
