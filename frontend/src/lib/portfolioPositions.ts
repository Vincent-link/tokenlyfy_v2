import type { PortfolioPositionRow } from '../api/portfolio';

export interface PositionDisplayRow {
  id: string;
  network: string;
  symbol: string;
  subtitle: string;
  accountAddress?: string;
  amountHuman?: string;
  amountLabel: string;
  usd?: number;
  apy?: string | null;
  status?: string;
  statusLabel: string;
  accountBalanceRaw?: string;
  delegatedAmountLabel?: string;
  rentReserveLabel?: string;
  statusIsEstimated: boolean;
  stakerAuthority?: string;
  withdrawerAuthority?: string;
  canDeactivate: boolean;
  canWithdraw: boolean;
}

export interface PositionAssetTotal {
  symbol: string;
  amount: number;
}

export interface PositionSummary {
  accountCount: number;
  assetTotals: PositionAssetTotal[];
  totalUsd: number;
}

function chainLabelFromKey(chainKey: string): string {
  if (chainKey.startsWith('solana')) return 'Solana';
  if (chainKey.includes('eip155:1')) return 'Ethereum';
  if (chainKey.includes('eip155:56')) return 'BSC';
  if (chainKey.includes('eip155:137')) return 'Polygon';
  return '链上';
}

function parseNumber(value?: string | null): number | undefined {
  if (value == null || value === '') return undefined;
  const parsed = Number.parseFloat(String(value).replace(/,/g, ''));
  return Number.isFinite(parsed) ? parsed : undefined;
}

function shortAddress(address: string): string {
  if (address.length <= 16) return address;
  return `${address.slice(0, 8)}...${address.slice(-6)}`;
}

export function positionStatusLabel(status?: string): string {
  switch (String(status || '').trim().toLowerCase()) {
    case 'active':
      return '生效中';
    case 'inactive':
      return '未委托 / 已解除';
    case 'activating':
      return '激活中';
    case 'deactivating':
      return '解除中';
    default:
      return status || '未知';
  }
}

/** Convert API positions into explicit asset rows and distinguish stake accounts. */
export function buildPositionDisplayRows(
  byChainPositions: Record<string, PortfolioPositionRow[]>,
): PositionDisplayRow[] {
  const rows: PositionDisplayRow[] = [];
  for (const [chainKey, positions] of Object.entries(byChainPositions)) {
    const network = chainLabelFromKey(chainKey);
    for (const [index, position] of positions.entries()) {
      const symbol = String(position.title || 'SOL').trim().toUpperCase() || 'SOL';
      const accountAddress = String(position.account_address || '').trim() || undefined;
      const baseSubtitle = String(position.subtitle || `${network} · 质押`).trim();
      const accountLabel = accountAddress
        ? `质押账户 ${shortAddress(accountAddress)}`
        : `质押账户 #${index + 1}`;
      const amountHuman = String(position.amount_human || '').trim() || undefined;

      rows.push({
        id: accountAddress || `${chainKey}-pos-${index}`,
        network,
        symbol,
        subtitle: `${baseSubtitle} · ${accountLabel}`,
        accountAddress,
        amountHuman,
        amountLabel: amountHuman ? `${amountHuman} ${symbol}` : '—',
        usd: parseNumber(position.usd_estimate),
        apy: position.apy_percent,
        status: position.status,
        statusLabel: position.status_is_estimated ? '状态待核实' : positionStatusLabel(position.status),
        statusIsEstimated: Boolean(position.status_is_estimated),
        delegatedAmountLabel: position.delegated_amount_raw != null
          ? `${formatPositionAmount(Number(position.delegated_amount_raw) / 1e9)} SOL` : undefined,
        rentReserveLabel: position.rent_reserve_raw != null
          ? `${formatPositionAmount(Number(position.rent_reserve_raw) / 1e9)} SOL` : undefined,
        accountBalanceRaw: String(position.account_balance_raw || '').trim() || undefined,
        stakerAuthority: String(position.staker_authority || '').trim() || undefined,
        withdrawerAuthority: String(position.withdrawer_authority || '').trim() || undefined,
        canDeactivate: Boolean(position.can_deactivate),
        canWithdraw: Boolean(position.can_withdraw),
      });
    }
  }
  return rows;
}

export function summarizePositionRows(rows: PositionDisplayRow[]): PositionSummary {
  const totals = new Map<string, number>();
  let totalUsd = 0;
  for (const row of rows) {
    const amount = parseNumber(row.amountHuman);
    if (amount !== undefined) {
      totals.set(row.symbol, (totals.get(row.symbol) || 0) + amount);
    }
    if (row.usd !== undefined) totalUsd += row.usd;
  }
  return {
    accountCount: rows.length,
    assetTotals: [...totals.entries()].map(([symbol, amount]) => ({ symbol, amount })),
    totalUsd,
  };
}

export function formatPositionAmount(value: number): string {
  return value.toLocaleString(undefined, {
    minimumFractionDigits: 0,
    maximumFractionDigits: 9,
  });
}
