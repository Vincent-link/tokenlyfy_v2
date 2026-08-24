import type { WalletActivityRow } from '../api/portfolio';

export type ActivitySourceFilter = 'all' | 'noa' | 'external';

export interface SelectedWalletActivities {
  visible: WalletActivityRow[];
  displayed: WalletActivityRow[];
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
