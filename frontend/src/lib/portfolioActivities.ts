import type { WalletActivityRow } from '../api/portfolio';

export type ActivitySourceFilter = 'all' | 'noa' | 'external';

export interface SelectedWalletActivities {
  visible: WalletActivityRow[];
  displayed: WalletActivityRow[];
}

function activityTimestamp(row: WalletActivityRow): number | undefined {
  if (typeof row.block_time === 'number' && Number.isFinite(row.block_time)) {
    return row.block_time * 1_000;
  }
  if (!row.time) return undefined;
  const parsed = Date.parse(row.time);
  return Number.isFinite(parsed) ? parsed : undefined;
}

/**
 * Merge paginated ledger rows without duplicating a signature. Incoming rows
 * are authoritative, then the complete list is ordered newest-first. Rows with
 * no usable timestamp keep their prior relative order instead of jumping on
 * each refresh.
 */
export function mergeWalletActivities(
  current: WalletActivityRow[],
  incoming: WalletActivityRow[],
): WalletActivityRow[] {
  const merged: WalletActivityRow[] = [];
  const keyedIndex = new Map<string, number>();
  for (const row of [...current, ...incoming]) {
    const key = String(row.signature || row.id || '').trim();
    const existingIndex = key ? keyedIndex.get(key) : undefined;
    if (existingIndex !== undefined) {
      merged[existingIndex] = row;
      continue;
    }
    if (key) keyedIndex.set(key, merged.length);
    merged.push(row);
  }
  return merged
    .map((row, stableIndex) => ({ row, stableIndex, timestamp: activityTimestamp(row) }))
    .sort((left, right) => {
      if (left.timestamp === undefined && right.timestamp === undefined) {
        return left.stableIndex - right.stableIndex;
      }
      if (left.timestamp === undefined) return 1;
      if (right.timestamp === undefined) return -1;
      return right.timestamp - left.timestamp || left.stableIndex - right.stableIndex;
    })
    .map(({ row }) => row);
}

/**
 * Keep filtering and collapsing independent from React rendering so a valid
 * API result cannot silently turn into an empty activity view.
 */
export function selectWalletActivities(
  activities: WalletActivityRow[],
  sourceFilter: ActivitySourceFilter,
  expanded: boolean,
  collapsedLimit = 5,
): SelectedWalletActivities {
  const visible = sourceFilter === 'noa'
    ? activities.filter((row) => row.source === 'noa_assisted')
    : sourceFilter === 'external'
      ? activities.filter((row) => row.source !== 'noa_assisted')
      : activities;

  return {
    visible,
    displayed: expanded ? visible : visible.slice(0, Math.max(0, collapsedLimit)),
  };
}
