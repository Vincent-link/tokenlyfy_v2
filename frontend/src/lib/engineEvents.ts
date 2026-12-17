import { getLocale, type Locale } from '../i18n/index.ts';

/** Public execution telemetry only; never render arbitrary engine payloads. */
export interface EngineEvent {
  type: 'run_started' | 'tool_started' | 'tool_completed'
    | 'run_completed' | 'run_cancelled' | 'run_failed';
  run_id: string;
  sequence: number;
  tool_name?: string;
  call_id?: string;
  status?: 'success' | 'error' | 'timeout' | 'cancelled' | 'denied';
  elapsed_ms?: number;
}

const TOOL_LABELS: Record<string, string> = {
  get_balance: '钱包余额工具',
  discover_solana_assets: '资产发现工具',
  inspect_solana_token_risk: '技术检查工具',
  compare_solana_tokens: '资产对比工具',
  preview_tx: '交易预览工具',
};
const OUTCOMES: Record<string, string> = {
  success: '查询完成', error: '查询失败', timeout: '查询超时',
  cancelled: '已取消', denied: '未获准执行',
};
const TOOL_LABELS_EN: Record<string, string> = {
  get_balance: 'Wallet Balance Tool',
  discover_solana_assets: 'Asset Discovery Tool',
  inspect_solana_token_risk: 'Token Risk Tool',
  compare_solana_tokens: 'Token Compare Tool',
  preview_tx: 'Trade Preview Tool',
};
const OUTCOMES_EN: Record<string, string> = {
  success: 'Completed',
  error: 'Failed',
  timeout: 'Timed out',
  cancelled: 'Cancelled',
  denied: 'Denied',
};
const LABEL_TO_TOOL: Record<string, string> = {
  ...Object.fromEntries(Object.entries(TOOL_LABELS).map(([tool, label]) => [label, tool])),
  ...Object.fromEntries(Object.entries(TOOL_LABELS_EN).map(([tool, label]) => [label, tool])),
  受限工具: 'unknown',
  'Restricted Tool': 'unknown',
};
const TYPES = new Set([
  'run_started', 'tool_started', 'tool_completed',
  'run_completed', 'run_cancelled', 'run_failed',
]);
const terminal = (type: string) => ['run_completed', 'run_cancelled', 'run_failed'].includes(type);

export function appendEngineEvent(previous: EngineEvent[], raw: unknown): EngineEvent[] {
  if (!raw || typeof raw !== 'object') return previous;
  const value = raw as EngineEvent;
  const last = previous[previous.length - 1];
  if (!TYPES.has(value.type) || !/^[a-f\d-]{32,36}$/i.test(value.run_id)
      || !Number.isSafeInteger(value.sequence) || value.sequence < 1 || value.sequence > 10000
      || (last && (last.run_id !== value.run_id || last.sequence >= value.sequence || terminal(last.type)))) {
    return previous;
  }
  const clean: EngineEvent = { type: value.type, run_id: value.run_id, sequence: value.sequence };
  if (value.type.startsWith('tool_')) {
    if (typeof value.call_id !== 'string' || !/^[a-f\d]{20}$/.test(value.call_id)) return previous;
    clean.call_id = value.call_id;
    clean.tool_name = Object.prototype.hasOwnProperty.call(TOOL_LABELS, value.tool_name ?? '') ? value.tool_name : 'unknown';
    if (value.type === 'tool_completed') {
      if (!Object.prototype.hasOwnProperty.call(OUTCOMES, value.status ?? '')) return previous;
      clean.status = value.status;
    }
  }
  if (typeof value.elapsed_ms === 'number' && Number.isFinite(value.elapsed_ms)
      && value.elapsed_ms >= 0 && value.elapsed_ms <= 86400000) clean.elapsed_ms = value.elapsed_ms;
  if (previous.length >= 128) return terminal(clean.type) ? [...previous.slice(0, 127), clean] : previous;
  return [...previous, clean];
}

export function engineProgressSteps(
  steps: string[],
  events: EngineEvent[],
  locale: Locale = getLocale(),
): string[] {
  const safeSteps = steps.filter((step): step is string => typeof step === 'string' && step.trim().length > 0);
  const tools = new Map<string, EngineEvent>();
  for (const event of events) {
    if (event.call_id) tools.set(event.call_id, event);
  }
  if (!tools.size) return safeSteps;
  const isEn = locale === 'en';
  const labels = isEn ? TOOL_LABELS_EN : TOOL_LABELS;
  const outcomes = isEn ? OUTCOMES_EN : OUTCOMES;
  const unknownLabel = isEn ? 'Restricted Tool' : '受限工具';
  const unconfirmedStatus = isEn ? 'Unconfirmed' : '结果尚未确认';
  const queryingStatus = isEn ? 'Querying' : '正在查询';
  const finished = events.some((event) => terminal(event.type));
  const toolSteps = [...tools.values()].map((event) => {
    const label = labels[event.tool_name ?? ''] ?? unknownLabel;
    const status = event.status ? outcomes[event.status] : finished ? unconfirmedStatus : queryingStatus;
    const duration =
      event.elapsed_ms === undefined
        ? ''
        : isEn
          ? ` (${(event.elapsed_ms / 1000).toFixed(1)}s)`
          : `（${(event.elapsed_ms / 1000).toFixed(1)} 秒）`;
    return `${label} · ${status}${duration}`;
  });
  const canonicalKey = (step: string) => {
    const prefix = step.split(' · ')[0];
    return LABEL_TO_TOOL[prefix] ?? prefix;
  };
  const toolKeys = new Set(toolSteps.map(canonicalKey));
  const result: string[] = [];
  const inserted = new Set<string>();
  for (const step of safeSteps) {
    const key = canonicalKey(step);
    if (!toolKeys.has(key)) result.push(step);
    else if (!inserted.has(key)) {
      result.push(...toolSteps.filter((line) => canonicalKey(line) === key));
      inserted.add(key);
    }
  }
  result.push(...toolSteps.filter((step) => !inserted.has(canonicalKey(step))));
  return result;
}
