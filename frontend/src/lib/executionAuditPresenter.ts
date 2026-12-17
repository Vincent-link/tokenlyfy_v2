import type { ExecutionAuditPreset, OhlcvCandle } from '../api/executionAudit.ts';
import type { Locale } from '../i18n/index.ts';

const SOLANA_MINT_RE = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/;

export interface VerdictPresentation {
  badgeText: string;
  tone: 'pass' | 'caution' | 'block';
  headline: string;
  canProceedAdvisory: boolean;
}

export function isValidSolanaMint(value: string): boolean {
  return SOLANA_MINT_RE.test(value.trim());
}

export function verdictPresentation(
  verdict: 'pass' | 'caution' | 'block',
  locale: Locale = 'en',
): VerdictPresentation {
  if (locale === 'zh') {
    if (verdict === 'pass') {
      return {
        badgeText: '放行 · 深度健康',
        tone: 'pass',
        headline: '交易前执行质量已通过 CoinGecko 流动性深度与确定性风控校验。',
        canProceedAdvisory: true,
      };
    }
    if (verdict === 'caution') {
      return {
        badgeText: '谨慎 · 注意风险',
        tone: 'caution',
        headline: '检测到较高的长尾波动、持仓集中或滑点风险，请核对下方警示后再决定是否签名。',
        canProceedAdvisory: true,
      };
    }
    return {
      badgeText: '阻断 · 硬风控拦截',
      tone: 'block',
      headline: '已触发交易前确定性安全闸门拦截（流动性过薄、报价严重偏离或存在安全硬风险）。',
      canProceedAdvisory: false,
    };
  }

  if (verdict === 'pass') {
    return {
      badgeText: 'PASS · SAFE DEPTH',
      tone: 'pass',
      headline: 'Pre-trade execution quality passed deterministic CoinGecko liquidity & risk checks.',
      canProceedAdvisory: true,
    };
  }
  if (verdict === 'caution') {
    return {
      badgeText: 'CAUTION · REVIEW RISK',
      tone: 'caution',
      headline: 'Elevated long-tail volatility, concentration, or slippage detected — review warnings before signing.',
      canProceedAdvisory: true,
    };
  }
  return {
    badgeText: 'BLOCK · HARD RISK GATE',
    tone: 'block',
    headline: 'Execution blocked by deterministic pre-trade safety gate (thin liquidity, adverse quote, or security blocker).',
    canProceedAdvisory: false,
  };
}

export function formatUsdCompact(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) return `$${(value / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (abs >= 1_000) return `$${(value / 1_000).toFixed(1)}K`;
  if (abs >= 1) return `$${value.toFixed(2)}`;
  if (abs >= 0.001) return `$${value.toFixed(5)}`;
  return `$${value.toExponential(3)}`;
}

export function formatBps(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(1)} bps`;
}

export function formatPct(value?: number | null, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—';
  return `${value.toFixed(digits)}%`;
}

export function formatPoolAge(hours?: number | null, locale: Locale = 'en'): string {
  if (hours == null || !Number.isFinite(hours)) return '—';
  if (hours < 24) return locale === 'zh' ? `${hours.toFixed(1)} 小时` : `${hours.toFixed(1)}h`;
  return locale === 'zh' ? `${(hours / 24).toFixed(1)} 天` : `${(hours / 24).toFixed(1)}d`;
}

export function sourceModeLabel(
  mode: 'live_coingecko' | 'live_geckoterminal' | 'offline_replay',
  locale: Locale = 'en',
): string {
  if (locale === 'zh') {
    if (mode === 'live_coingecko') return 'CoinGecko Pro 链上实时数据';
    if (mode === 'live_geckoterminal') return 'CoinGecko 链上实时数据（GeckoTerminal）';
    return '确定性离线复现样本';
  }
  if (mode === 'live_coingecko') return 'Live CoinGecko Pro Onchain API';
  if (mode === 'live_geckoterminal') return 'Live CoinGecko Onchain (GeckoTerminal)';
  return 'Deterministic Offline Replay';
}

const PRESET_ZH_MAP: Record<string, { label: string; description: string }> = {
  deep_major_sol_usdc: {
    label: '深池主流对照：1 SOL → USDC',
    description: '高流动性基准交易对，验证低偏离、深储备与风控放行。',
  },
  longtail_bonk_live: {
    label: '实时长尾审计：2 SOL → BONK',
    description: '实时拉取 CoinGecko Solana DEX 池子、24h K 线波动、买卖盘流向与持仓集中度。',
  },
  large_order_stress_jup: {
    label: '大单冲击压测：250 SOL → JUP',
    description: '大额订单压力测试，校验下单占池深度比与波动率自适应滑点。',
  },
  thin_pool_trap_replay: {
    label: '薄池跑路陷阱（确定性阻断）',
    description: '可复现离线样本：建池 4 小时、池深 $9.2K、88% 卖盘、增发权限未放弃、+612 bps 劣质报价。',
  },
};

export function localizePreset(preset: ExecutionAuditPreset, locale: Locale): { label: string; description: string } {
  if (locale === 'zh' && PRESET_ZH_MAP[preset.id]) {
    return PRESET_ZH_MAP[preset.id];
  }
  return { label: preset.label, description: preset.description };
}

export function localizeTokenDisplayName(name: string, locale: Locale): string {
  if (locale === 'zh' && name === 'Thin-Pool Long-Tail Demo Token') {
    return '薄池长尾演示代币';
  }
  return name;
}

const FINDING_ZH_RULES: ReadonlyArray<[RegExp, (...args: string[]) => string]> = [
  [
    /^Missing CoinGecko top-pool liquidity depth data\.$/,
    () => '缺少 CoinGecko 头号池流动性深度数据。',
  ],
  [
    /^Ultra-thin top pool reserve \((\$[\d,]+) < \$15,000 threshold\): severe slippage and rug risk\.$/,
    (_, reserve) => `头号池储备极薄（${reserve} < $15,000 红线）：存在严重滑点与撤池跑路风险。`,
  ],
  [
    /^Shallow top DEX pool \((\$[\d,]+) < \$100,000\); split large orders\.$/,
    (_, reserve) => `头号 DEX 池较浅（${reserve} < $100,000），大额交易建议拆单。`,
  ],
  [
    /^Deep primary DEX pool liquidity \((\$[\d,]+) on ([^)]+)\)\.$/,
    (_, reserve, dex) => `主 DEX 池流动性充足（${dex} 储备 ${reserve}）。`,
  ],
  [
    /^Order size \((\$[\d,]+)\) is ([\d.]+)% of top pool depth \(>= 5% hard cap\)\.$/,
    (_, size, pct) => `下单金额（${size}）占头号池深度的 ${pct}%（已达到 >= 5% 硬上限）。`,
  ],
  [
    /^Order consumes ([\d.]+)% of top pool reserve; elevated price impact likely\.$/,
    (_, pct) => `本次下单占头号池储备的 ${pct}%，可能产生较高价格冲击。`,
  ],
  [
    /^Order size is well within top pool depth \(([\d.]+)%\)\.$/,
    (_, pct) => `下单规模远低于头号池深度上限（仅占 ${pct}%）。`,
  ],
  [
    /^Adverse execution deviation: Jupiter quote is \+([\d.]+) bps worse than CoinGecko reference \(>= 400 bps limit\)\.$/,
    (_, bps) => `报价严重不利：Jupiter 报价劣于 CoinGecko 参考价 +${bps} bps（超过 400 bps 硬上限）。`,
  ],
  [
    /^Jupiter execution price is \+([\d.]+) bps above CoinGecko reference price\.$/,
    (_, bps) => `Jupiter 执行价格高于 CoinGecko 参考价 +${bps} bps。`,
  ],
  [
    /^Large negative spread \(([-+\d.]+) bps vs CoinGecko\); verify pool price freshness before signing\.$/,
    (_, bps) => `与 CoinGecko 参考价存在较大负偏离（${bps} bps），签名前请核实池子价格是否陈旧。`,
  ],
  [
    /^Jupiter quote aligns closely with CoinGecko reference \(([-+\d.]+) bps\)\.$/,
    (_, bps) => `Jupiter 报价与 CoinGecko 参考价高度一致（偏离 ${bps} bps）。`,
  ],
  [
    /^Jupiter reported price impact ([\d.]+)% exceeds 5\.0% safety ceiling\.$/,
    (_, pct) => `Jupiter 报告的价格冲击达 ${pct}%，超过 5.0% 安全上限。`,
  ],
  [
    /^Elevated Jupiter price impact \(([\d.]+)%\)\.$/,
    (_, pct) => `Jupiter 价格冲击偏高（${pct}%）。`,
  ],
  [
    /^Primary pool is brand new \(([\d.]+)h old < 24h\)\.$/,
    (_, hrs) => `主交易池刚创建不久（仅 ${hrs} 小时 < 24 小时）。`,
  ],
  [
    /^Primary pool has limited history \(([\d.]+) days old\)\.$/,
    (_, days) => `主交易池链上历史较短（仅 ${days} 天）。`,
  ],
  [
    /^Established primary pool \(([\d.]+) days on-chain history\)\.$/,
    (_, days) => `主交易池运行成熟（链上历史 ${days} 天）。`,
  ],
  [
    /^Heavy 24h sell pressure \(([\d.]+)% buys across ([\d,]+) trades\)\.$/,
    (_, pct, trades) => `24 小时卖压沉重（共 ${trades} 笔成交，买单仅占 ${pct}%）。`,
  ],
  [
    /^Extreme one-sided buy skew \(([\d.]+)% buys\); monitor for pump\/exit risk\.$/,
    (_, pct) => `24 小时单边买盘极端集中（买单占 ${pct}%），需警惕拉盘出货风险。`,
  ],
  [
    /^Balanced 24h order flow \(([\d.]+)% buys \/ ([\d.]+)% sells\)\.$/,
    (_, buys, sells) => `24 小时买卖盘流向均衡（买盘 ${buys}% / 卖盘 ${sells}%）。`,
  ],
  [
    /^Extreme 24h realized volatility \(([\d.]+)%\)\.$/,
    (_, vol) => `24 小时已实现波动率极高（${vol}%）。`,
  ],
  [
    /^Elevated 24h realized volatility \(([\d.]+)%\)\.$/,
    (_, vol) => `24 小时已实现波动率偏高（${vol}%）。`,
  ],
  [
    /^Contained 24h realized volatility \(([\d.]+)%\)\.$/,
    (_, vol) => `24 小时已实现波动率处于可控区间（${vol}%）。`,
  ],
  [
    /^Steep 24h intraday drawdown \(([\d.]+)%\)\.$/,
    (_, dd) => `24 小时日内最大回撤较深（${dd}%）。`,
  ],
  [
    /^CoinGecko security telemetry flagged token as a potential honeypot\.$/,
    () => 'CoinGecko 安全遥测已将该代币标记为潜在蜜罐（存在只进不出风险）。',
  ],
  [
    /^Mint authority is still active \(supply can be inflated\)\.$/,
    () => '增发权限仍未撤销（Mint Authority 有效，代币供应量可被增发）。',
  ],
  [
    /^Mint authority revoked\.$/,
    () => '增发权限已撤销（Mint Authority 已放弃）。',
  ],
  [
    /^Freeze authority is still active \(accounts can be frozen\)\.$/,
    () => '冻结权限仍未撤销（Freeze Authority 有效，持币账户可能被冻结）。',
  ],
  [
    /^Freeze authority revoked\.$/,
    () => '冻结权限已撤销（Freeze Authority 已放弃）。',
  ],
  [
    /^High top-10 holder concentration \(([\d.]+)%\)\.$/,
    (_, pct) => `前 10 大持仓地址集中度过高（占 ${pct}%）。`,
  ],
  [
    /^Moderate top-10 holder concentration \(([\d.]+)%\)\.$/,
    (_, pct) => `前 10 大持仓地址集中度偏高（占 ${pct}%）。`,
  ],
  [
    /^Distributed holder base \(top 10 hold ([\d.]+)%\)\.$/,
    (_, pct) => `持币分布较分散（前 10 合计占 ${pct}%）。`,
  ],
  [
    /^Developer wallet holds ([\d.]+)% of supply\.$/,
    (_, pct) => `开发者钱包持有总供应量的 ${pct}%。`,
  ],
];

export function localizeAuditFinding(text: string, locale: Locale): string {
  if (locale !== 'zh') return text;
  for (const [pattern, formatter] of FINDING_ZH_RULES) {
    const match = text.match(pattern);
    if (match) {
      return formatter(...match);
    }
  }
  return text;
}

export interface SparklineGeometry {
  points: string;
  minPrice: number;
  maxPrice: number;
  changePct: number | null;
}

export function buildOhlcvSparkline(
  candles: OhlcvCandle[],
  width = 320,
  height = 76,
  padding = 6,
): SparklineGeometry | null {
  if (!candles || candles.length < 2) return null;
  const closes = candles.map((c) => c.close).filter((v) => Number.isFinite(v) && v > 0);
  if (closes.length < 2) return null;

  const minPrice = Math.min(...closes);
  const maxPrice = Math.max(...closes);
  const span = maxPrice - minPrice;
  const usableW = Math.max(1, width - padding * 2);
  const usableH = Math.max(1, height - padding * 2);

  const coords = closes.map((price, idx) => {
    const x = padding + (idx / (closes.length - 1)) * usableW;
    const norm = span > 0 ? (price - minPrice) / span : 0.5;
    const y = padding + (1 - norm) * usableH;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const first = closes[0];
  const last = closes[closes.length - 1];
  const changePct = first > 0 ? ((last - first) / first) * 100 : null;

  return {
    points: coords.join(' '),
    minPrice,
    maxPrice,
    changePct: changePct != null ? Number(changePct.toFixed(2)) : null,
  };
}
