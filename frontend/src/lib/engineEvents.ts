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

export function engineProgressSteps(steps: string[], events: EngineEvent[]): string[] {
  const safeSteps = steps.filter((step): step is string => typeof step === 'string' && step.trim().length > 0);
  const tools = new Map<string, EngineEvent>();
  for (const event of events) {
    if (event.call_id) tools.set(event.call_id, event);
  }
  if (!tools.size) return safeSteps;
  const finished = events.some((event) => terminal(event.type));
  const toolSteps = [...tools.values()].map((event) => {
    const label = TOOL_LABELS[event.tool_name ?? ''] ?? '受限工具';
    const status = event.status ? OUTCOMES[event.status] : finished ? '结果尚未确认' : '正在查询';
    const duration = event.elapsed_ms === undefined ? '' : `（${(event.elapsed_ms / 1000).toFixed(1)} 秒）`;
    return `${label} · ${status}${duration}`;
  });
  const prefixes = new Set(toolSteps.map((step) => step.split(' · ')[0]));
  const result: string[] = [];
  const inserted = new Set<string>();
  for (const step of safeSteps) {
    const prefix = step.split(' · ')[0];
    if (!prefixes.has(prefix)) result.push(step);
    else if (!inserted.has(prefix)) {
      result.push(...toolSteps.filter((line) => line.startsWith(`${prefix} · `)));
      inserted.add(prefix);
    }
  }
  result.push(...toolSteps.filter((step) => !inserted.has(step.split(' · ')[0])));
  return result;
}
