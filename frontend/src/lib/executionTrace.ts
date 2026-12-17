export interface ExecutionTraceStep {
  title: string;
  detail?: string;
}

export type ThinkingStepState = 'done' | 'active' | 'warning';

export interface ThinkingStep extends ExecutionTraceStep {
  state: ThinkingStepState;
  duration?: string;
}

const STEP_SEPARATOR = ' · ';
const TRAILING_DURATION_RE = /^(.*?)\s*[（(]\s*(\d+(?:\.\d+)?)\s*(秒|ms|s)\s*[）)]$/i;
const WARNING_STEP_RE = /失败|超时|不可用|已取消|未获准|错误|中断|failed|timed?\s*out|unavailable|cancell?ed|denied|error|interrupted/i;
const ACTIVE_STEP_RE = /正在|查询中|解析中|处理中|加载中|校验中|生成中|fetching|querying|parsing|analyzing|identifying|processing|loading|checking|verifying|generating|organizing|preparing|finding|comparing|estimating|reading|still|in progress/i;
const DONE_STEP_RE = /完成|已确认|已识别|已确定|已就绪|已同步|completed|done|confirmed|identified|determined|ready|synced/i;
const BOILERPLATE_TITLES = new Set([
  '回答生成',
  '后续建议',
  '会话上下文',
  'Answer Generation',
  'Follow-up Suggestions',
  'Session Context',
]);

export function parseExecutionTraceSteps(text?: string | null): ExecutionTraceStep[] {
  if (!text) return [];
  const steps: ExecutionTraceStep[] = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const sepIndex = line.indexOf(STEP_SEPARATOR);
    if (sepIndex !== -1) {
      const title = line.slice(0, sepIndex).trim();
      const detail = line.slice(sepIndex + STEP_SEPARATOR.length).trim();
      if (title && detail) {
        steps.push({ title, detail });
        continue;
      }
    }
    steps.push({ title: line });
  }
  return steps;
}

function extractStepDuration(detail?: string): { detail?: string; duration?: string } {
  if (!detail) return {};
  const match = detail.match(TRAILING_DURATION_RE);
  if (!match) return { detail };
  const cleanedDetail = match[1].trim();
  const value = match[2];
  const unit = match[3].toLowerCase() === '秒' ? 's' : match[3].toLowerCase();
  return {
    ...(cleanedDetail ? { detail: cleanedDetail } : {}),
    duration: `${value}${unit}`,
  };
}

function resolveStepState(
  step: ExecutionTraceStep,
  index: number,
  total: number,
  isStreaming: boolean,
): ThinkingStepState {
  const combined = `${step.title} ${step.detail ?? ''}`;
  if (WARNING_STEP_RE.test(combined)) return 'warning';
  if (!isStreaming) return 'done';
  if (ACTIVE_STEP_RE.test(combined)) return 'active';
  if (index === total - 1 && !DONE_STEP_RE.test(step.detail ?? '')) return 'active';
  return 'done';
}

export function parseThinkingSteps(
  input: string | readonly string[] | null | undefined,
  options?: { isStreaming?: boolean },
): ThinkingStep[] {
  const rawText = typeof input === 'string' ? input : Array.isArray(input) ? input.join('\n') : null;
  const baseSteps = parseExecutionTraceSteps(rawText);
  if (!baseSteps.length) return [];
  const isStreaming = Boolean(options?.isStreaming);
  return baseSteps.map((step, index) => {
    const { detail, duration } = extractStepDuration(step.detail);
    return {
      title: step.title,
      ...(detail ? { detail } : {}),
      ...(duration ? { duration } : {}),
      state: resolveStepState(step, index, baseSteps.length, isStreaming),
    };
  });
}

export function summarizeThinkingSteps(
  steps: readonly ExecutionTraceStep[],
  maxItems = 3,
): string {
  if (!steps.length || maxItems <= 0) return '';
  const uniqueTitles: string[] = [];
  for (const step of steps) {
    const title = step.title.trim();
    if (title && !uniqueTitles.includes(title)) uniqueTitles.push(title);
  }
  if (uniqueTitles.length <= maxItems) return uniqueTitles.join(' → ');

  const salient = uniqueTitles.filter((title) => !BOILERPLATE_TITLES.has(title));
  let picked: string[];
  if (salient.length >= maxItems) {
    picked = [...salient.slice(0, maxItems - 1), salient[salient.length - 1]];
  } else {
    picked = [...salient];
    for (const title of uniqueTitles) {
      if (picked.length >= maxItems) break;
      if (!picked.includes(title)) picked.push(title);
    }
    picked.sort((a, b) => uniqueTitles.indexOf(a) - uniqueTitles.indexOf(b));
  }
  return picked.join(' → ');
}

export function formatThinkingDuration(durationMs?: number | null): string | undefined {
  if (durationMs == null || !Number.isFinite(durationMs) || durationMs < 100) return undefined;
  const seconds = durationMs / 1000;
  if (seconds < 10) return `${seconds.toFixed(1)} 秒`;
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded} 秒`;
  const minutes = Math.floor(rounded / 60);
  const rem = rounded % 60;
  return rem > 0 ? `${minutes} 分 ${rem} 秒` : `${minutes} 分`;
}
