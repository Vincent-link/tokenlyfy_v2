import type { PortfolioAnalytics } from '../api/portfolio';

type PnlTone = 'pnl-positive' | 'pnl-negative' | '';

interface PnlMetric {
  value: string;
  detail: string;
  tone: PnlTone;
}

interface PortfolioPnlPresentation {
  netLabel: string;
  realized: PnlMetric;
  fees: { value: string; usd: string; detail: string };
  net: PnlMetric;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatUsd(value: number): string {
  const absolute = Math.abs(value);
  if (absolute > 0 && absolute < 0.00000001) return '<$0.00000001';
  return `$${absolute.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: absolute > 0 && absolute < 0.01 ? 8 : 2,
  })}`;
}

function signedUsd(value: number): string {
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatUsd(value)}`;
}

function tone(value: unknown): PnlTone {
  if (!isFiniteNumber(value) || value === 0) return '';
  return value > 0 ? 'pnl-positive' : 'pnl-negative';
}

function count(value: unknown): number {
  return isFiniteNumber(value) && value > 0 ? Math.floor(value) : 0;
}

/** Present only server-calculated P&L; an incomplete net amount is never inferred. */
export function buildPortfolioPnlPresentation(
  analytics?: PortfolioAnalytics | null,
): PortfolioPnlPresentation {
  if (!analytics) {
    return {
      netLabel: '已识别净盈亏（扣网络费后）',
      realized: { value: '同步中…', detail: '已同步范围内的已识别卖出收益', tone: '' },
      fees: { value: '同步中…', usd: '', detail: '仅统计本钱包实际支付的网络费' },
      net: { value: '同步中…', detail: '包含已实现、未实现盈亏及网络费', tone: '' },
    };
  }

  const closedCount = analytics.closed_positions?.length ?? 0;
  const gross = analytics.summary.realized_pnl_usd;
  const realized: PnlMetric = {
    value: isFiniteNumber(gross) ? signedUsd(gross) : '待完善',
    detail: closedCount > 0
      ? `已同步范围 · 含 ${closedCount} 种已清仓资产的收益`
      : '已同步范围内的已识别卖出收益',
    tone: tone(gross),
  };

  const fees = analytics.fees;
  let feePresentation = {
    value: '待补齐',
    usd: '等待网络费记录与历史价格',
    detail: '仅统计本钱包实际支付，不含他人代付',
  };
  if (fees) {
    const unknownCount = count(fees.unknown_count);
    const unpricedCount = count(fees.unpriced_count);
    const paidCount = count(fees.paid_count);
    const feeDetails = [`${paidCount} 笔已核实钱包支付`];
    if (unknownCount) feeDetails.push(`${unknownCount} 笔费用金额待补齐`);
    if (unpricedCount) feeDetails.push(`${unpricedCount} 笔缺费用发生时的 SOL 价格`);
    if (count(fees.estimated_price_count)) feeDetails.push(`${count(fees.estimated_price_count)} 笔按附近时点行情估算`);
    const paidSol = isFiniteNumber(fees.paid_sol) && fees.paid_sol >= 0
      ? `${fees.paid_sol.toLocaleString('zh-CN', { maximumFractionDigits: 9 })} SOL`
      : '待核实';
    const fullyPriced = isFiniteNumber(fees.total_usd) && fees.total_usd >= 0;
    feePresentation = {
      value: paidSol,
      usd: fullyPriced
        ? `网络费美元折算 ${formatUsd(fees.total_usd!)}`
        : isFiniteNumber(fees.priced_usd) && fees.priced_usd >= 0
          ? `已折算小计 ${formatUsd(fees.priced_usd)} · 尚未完整`
          : '美元费用待折算',
      detail: `${feeDetails.join('；')}。不含他人代付`,
    };
  }

  const netValue = analytics.summary.net_pnl_usd;
  const netComplete = analytics.summary.net_pnl_status === 'complete' && isFiniteNumber(netValue);
  const knownNet = analytics.summary.known_net_pnl_usd;
  const showKnown = !netComplete && isFiniteNumber(knownNet);
  const missing: string[] = [];
  if (!analytics.history_complete) missing.push('尚未同步的交易记录');
  if (!fees) missing.push('网络费记录与历史价格');
  else {
    if (count(fees.unknown_count)) missing.push('部分交易的网络费金额');
    if (count(fees.unpriced_count)) missing.push('费用发生时的 SOL 价格');
    if (count(fees.unknown_basis_count)) missing.push('支付费用所用 SOL 的成本');
  }
  if (!netComplete && !missing.length) missing.push('部分资产的历史成交价格或成本');

  return {
    netLabel: showKnown ? '已知成本部分净盈亏' : '已识别净盈亏（扣网络费后）',
    realized,
    fees: feePresentation,
    net: {
      value: netComplete ? signedUsd(netValue) : showKnown ? `${signedUsd(knownNet)}（部分）` : '待完善',
      detail: netComplete
        ? '已同步范围 · 含已实现、未实现盈亏及网络费'
        : `${showKnown ? '已扣除已知成本部分的网络费；' : ''}仍需补齐${missing.join('、')}，未知部分未计入`,
      tone: netComplete ? tone(netValue) : showKnown ? tone(knownNet) : '',
    },
  };
}
