import type { PriceAlertDraft } from '../../api/alerts';
import {
  type ChatDepositCardPayload,
  type ChatPortfolioCardPayload,
  type ChatQuickAction,
  type ChatReplyState,
  type ChatSwapIntentPayload,
  type ChatTradeDraftPayload,
  type ChatTradeStatusPayload
} from '../../api/chat';
import type { MemoryUpdatePayload } from '../../api/memory';
import { type ChatMessageRow } from '../../api/sessions';
import { normalizeChatAssets, type ChatSelectedAsset } from '../../lib/chatAssets';
import {
  getPublicHistoryAnalysis
} from '../../lib/chatHistoryPolicy';

export interface Message extends ChatReplyState {
  selected_assets?: ChatSelectedAsset[];
  id?: number;
  role: 'user' | 'assistant';
  content: string;
  /** 后端生成并持久化的结构化推荐动作。 */
  quick_actions?: ChatQuickAction[];
  /** 脱敏后的公开执行步骤；绝不承载模型私有推理。 */
  executionSteps?: string | null;
  /** 本轮实时思考耗时（毫秒，仅前端当前会话展示用）。 */
  thinkingDurationMs?: number;
  deposit_card?: ChatDepositCardPayload | null;
  portfolio_card?: ChatPortfolioCardPayload | null;
  swap_intent?: ChatSwapIntentPayload | null;
  price_alert_draft?: PriceAlertDraft | null;
  trade_status?: ChatTradeStatusPayload | null;
  trade_draft?: ChatTradeDraftPayload | null;
  memory_update?: MemoryUpdatePayload | null;
  /** 从持久化会话恢复的审计快照；其中交易卡必须只读。 */
  isHistory?: boolean;
}

export const RECOMMENDED_PROMPTS_TIMEOUT_MS = 8_000;

export const HISTORY_LOAD_TIMEOUT_MS = 15_000;

export const HISTORY_LOAD_TIMEOUT_ERROR = 'history_load_timeout';

export function messageRenderKey(message: Message, index: number): string {
  return message.id != null ? `message-${message.id}` : `local-${index}`;
}

export function sessionMessageToView(message: ChatMessageRow): Message | null {
  if (message.role !== 'user' && message.role !== 'assistant') return null;
  const meta = message.meta;
  return {
    id: message.id,
    role: message.role,
    content: message.content,
    selected_assets: normalizeChatAssets(meta?.selected_assets),
    reply_state: meta?.reply_state,
    error_code: meta?.error_code,
    retryable: meta?.retryable,
    quick_actions: meta?.quick_actions ?? undefined,
    executionSteps: getPublicHistoryAnalysis(meta),
    deposit_card: meta?.deposit_card ?? undefined,
    portfolio_card: meta?.portfolio_card ?? undefined,
    swap_intent: meta?.swap_intent ?? undefined,
    price_alert_draft: meta?.price_alert_draft ?? undefined,
    trade_status: meta?.trade_status ?? undefined,
    trade_draft: meta?.trade_draft ?? undefined,
    memory_update: meta?.memory_update ?? undefined,
    isHistory: true,
  };
}

export function sessionMessagesToView(messages: ChatMessageRow[]): Message[] {
  return messages
    .map(sessionMessageToView)
    .filter((message): message is Message => message !== null);
}

export function shouldRetryChatWithoutSession(err: unknown): boolean {
  const msg = String(err);
  return (
    msg.includes('无权访问该会话') ||
    msg.includes('会话不存在') ||
    msg.includes('Unauthorized access')
  );
}

function apiErrorStatus(err: unknown): number | undefined {
  if (err instanceof Error && 'status' in err) {
    const status = (err as { status?: unknown }).status;
    if (typeof status === 'number') return status;
  }
  return undefined;
}

export function friendlyChatError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err ?? '');
  const msg = raw.replace(/^(?:ApiError|Error):\s*/i, '').trim();
  if (
    /LLM API Key|Authentication Fails|api key.*invalid|incorrect api key|LLM_API_KEY/i.test(msg)
  ) {
    return (
      'LLM API Key 无效或已过期。请在项目根目录 .env 更新 LLM_API_KEY（DeepSeek）后重启后端，再重试对话。'
    );
  }
  if (/Failed to fetch|NetworkError|net::ERR|fetch.*error/i.test(msg)) {
    return (
      '无法连接后端，请确认 API 已启动（:8000）。' +
      '若开了系统代理（如 v2rayN），请将 127.0.0.1 加入代理绕过列表后刷新重试。'
    );
  }
  const status = apiErrorStatus(err);
  if (status !== undefined) {
    if (
      status >= 500 &&
      (!msg || /^(?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout|HTTP\s*5\d\d)$/i.test(msg))
    ) {
      return status === 503
        ? '服务暂时繁忙，请稍后重试。'
        : '服务暂时不可用，请稍后重试。';
    }
    return msg || '请求失败，请稍后重试。';
  }
  if (/^(?:Internal Server Error|Bad Gateway|Service Unavailable|Gateway Timeout|HTTP\s*5\d\d)$/i.test(msg)) {
    return '服务暂时不可用，请稍后重试。';
  }
  return msg || '请求失败，请稍后重试。';
}

export function solanaAddressFromUserId(userId?: string): string {
  if (!userId?.startsWith('addr_sol_')) return '';
  return userId.slice('addr_sol_'.length);
}
