import type { PortfolioAnalytics } from '../api/portfolio';
import { formatNumberLocale, getLocale, type Locale } from '../i18n/index.ts';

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

function formatUsd(value: number, locale: Locale): string {
  const absolute = Math.abs(value);
  if (absolute > 0 && absolute < 0.00000001) return '<$0.00000001';
  return `$${absolute.toLocaleString(formatNumberLocale(locale), {
    minimumFractionDigits: 2,
    maximumFractionDigits: absolute > 0 && absolute < 0.01 ? 8 : 2,
  })}`;
}

function signedUsd(value: number, locale: Locale): string {
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatUsd(value, locale)}`;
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
  locale: Locale = getLocale(),
): PortfolioPnlPresentation {
  const isEn = locale === 'en';
  const numLocale = formatNumberLocale(locale);

  if (!analytics) {
    return {
      netLabel: isEn ? 'Identified Net PnL (After Fees)' : '已识别净盈亏（扣网络费后）',
      realized: {
        value: isEn ? 'Syncing…' : '同步中…',
        detail: isEn ? 'Realized sell gains within synced history' : '已同步范围内的已识别卖出收益',
        tone: '',
      },
      fees: {
        value: isEn ? 'Syncing…' : '同步中…',
        usd: '',
        detail: isEn ? 'Network fees paid by this wallet only' : '仅统计本钱包实际支付的网络费',
      },
      net: {
        value: isEn ? 'Syncing…' : '同步中…',
        detail: isEn ? 'Includes realized, unrealized PnL & network fees' : '包含已实现、未实现盈亏及网络费',
        tone: '',
      },
    };
  }

  const closedCount = analytics.closed_positions?.length ?? 0;
  const gross = analytics.summary.realized_pnl_usd;
  const realized: PnlMetric = {
    value: isFiniteNumber(gross) ? signedUsd(gross, locale) : isEn ? 'Pending' : '待完善',
    detail: closedCount > 0
      ? isEn
        ? `Synced range · includes ${closedCount} closed position(s)`
        : `已同步范围 · 含 ${closedCount} 种已清仓资产的收益`
      : isEn
        ? 'Realized sell gains within synced history'
        : '已同步范围内的已识别卖出收益',
    tone: tone(gross),
  };

  const fees = analytics.fees;
  let feePresentation = {
    value: isEn ? 'Pending' : '待补齐',
    usd: isEn ? 'Waiting for fee records & historical prices' : '等待网络费记录与历史价格',
    detail: isEn ? 'Wallet-paid fees only (excludes third-party payers)' : '仅统计本钱包实际支付，不含他人代付',
  };
  if (fees) {
    const unknownCount = count(fees.unknown_count);
    const unpricedCount = count(fees.unpriced_count);
    const paidCount = count(fees.paid_count);
    const feeDetails = [
      isEn ? `${paidCount} wallet-paid tx(s) verified` : `${paidCount} 笔已核实钱包支付`,
    ];
    if (unknownCount) {
      feeDetails.push(isEn ? `${unknownCount} fee amount(s) pending` : `${unknownCount} 笔费用金额待补齐`);
    }
    if (unpricedCount) {
      feeDetails.push(isEn ? `${unpricedCount} missing SOL price at tx time` : `${unpricedCount} 笔缺费用发生时的 SOL 价格`);
    }
    if (count(fees.estimated_price_count)) {
      feeDetails.push(
        isEn
          ? `${count(fees.estimated_price_count)} estimated from nearby price`
          : `${count(fees.estimated_price_count)} 笔按附近时点行情估算`,
      );
    }
    const paidSol = isFiniteNumber(fees.paid_sol) && fees.paid_sol >= 0
      ? `${fees.paid_sol.toLocaleString(numLocale, { maximumFractionDigits: 9 })} SOL`
      : isEn ? 'Pending' : '待核实';
    const fullyPriced = isFiniteNumber(fees.total_usd) && fees.total_usd >= 0;
    feePresentation = {
      value: paidSol,
      usd: fullyPriced
        ? isEn
          ? `Fee USD est. ${formatUsd(fees.total_usd!, locale)}`
          : `网络费美元折算 ${formatUsd(fees.total_usd!, locale)}`
        : isFiniteNumber(fees.priced_usd) && fees.priced_usd >= 0
          ? isEn
            ? `Priced subtotal ${formatUsd(fees.priced_usd, locale)} · incomplete`
            : `已折算小计 ${formatUsd(fees.priced_usd, locale)} · 尚未完整`
          : isEn
            ? 'USD fee conversion pending'
            : '美元费用待折算',
      detail: isEn
        ? `${feeDetails.join('; ')}. Excludes third-party payers`
        : `${feeDetails.join('；')}。不含他人代付`,
    };
  }

  const netValue = analytics.summary.net_pnl_usd;
  const netComplete = analytics.summary.net_pnl_status === 'complete' && isFiniteNumber(netValue);
  const knownNet = analytics.summary.known_net_pnl_usd;
  const showKnown = !netComplete && isFiniteNumber(knownNet);
  const missing: string[] = [];
  if (!analytics.history_complete) missing.push(isEn ? 'unsynced transactions' : '尚未同步的交易记录');
  if (!fees) missing.push(isEn ? 'network fees & historical prices' : '网络费记录与历史价格');
  else {
    if (count(fees.unknown_count)) missing.push(isEn ? 'some transaction fees' : '部分交易的网络费金额');
    if (count(fees.unpriced_count)) missing.push(isEn ? 'SOL price at fee time' : '费用发生时的 SOL 价格');
    if (count(fees.unknown_basis_count)) missing.push(isEn ? 'cost basis of SOL spent on fees' : '支付费用所用 SOL 的成本');
  }
  if (!netComplete && !missing.length) {
    missing.push(isEn ? 'some historical prices or cost basis' : '部分资产的历史成交价格或成本');
  }

  return {
    netLabel: showKnown
      ? isEn ? 'Partial Net PnL (Known Cost Basis)' : '已知成本部分净盈亏'
      : isEn ? 'Identified Net PnL (After Fees)' : '已识别净盈亏（扣网络费后）',
    realized,
    fees: feePresentation,
    net: {
      value: netComplete
        ? signedUsd(netValue, locale)
        : showKnown
          ? isEn
            ? `${signedUsd(knownNet, locale)} (Partial)`
            : `${signedUsd(knownNet, locale)}（部分）`
          : isEn ? 'Pending' : '待完善',
      detail: netComplete
        ? isEn
          ? 'Synced range · includes realized, unrealized PnL & fees'
          : '已同步范围 · 含已实现、未实现盈亏及网络费'
        : isEn
          ? `${showKnown ? 'Fees on known-basis holdings deducted; ' : ''}missing ${missing.join(', ')} — excluded from total`
          : `${showKnown ? '已扣除已知成本部分的网络费；' : ''}仍需补齐${missing.join('、')}，未知部分未计入`,
      tone: netComplete ? tone(netValue) : showKnown ? tone(knownNet) : '',
    },
  };
}
