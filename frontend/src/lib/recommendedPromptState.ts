import type { RecommendedPrompt } from '../api/prompts';

export type RecommendedPromptStatus = 'idle' | 'loading' | 'ready' | 'error';

export interface RecommendedPromptState {
  ownerId?: string;
  status: RecommendedPromptStatus;
  prompts: RecommendedPrompt[];
  fallbackBatch?: number;
}

/**
 * Local, non-personalized safety net. These remain useful when the
 * personalization endpoint is slow or temporarily unavailable, so the home
 * screen never promises questions and then renders an empty area.
 */
export const RECOMMENDED_PROMPT_BATCH_SIZE = 10;

const FALLBACK_TOPICS = [
  ['portfolio', '显示我的持仓和总余额'],
  ['history', '帮我复盘最近的交易'],
  ['risk', '我的持仓是不是太集中了？'],
  ['discovery', '找找流动性较好的 Solana 代币'],
  ['trading', '我想兑换代币，先看报价'],
  ['alerts', '帮我设置一个价格提醒'],
  ['portfolio', '我的盈亏还有哪些成本没算上？'],
  ['tools', '我的 SOL 够付网络费吗？'],
  ['history', '最近有没有没完成的交易？'],
  ['risk', '帮我检查持仓代币的风险'],
  ['portfolio', '看看我最大的几笔持仓'],
  ['trading', '小额兑换，费用划算吗？'],
  ['staking', '查看我的 SOL 质押状态'],
  ['tools', '查一下钱包可用余额'],
  ['discovery', '帮我比较两个 Solana 代币'],
  ['history', '哪些交易是通过 Noa 完成的？'],
  ['portfolio', '账面盈利扣掉费用还剩多少？'],
  ['alerts', '查看我设置的价格提醒'],
  ['risk', '同名代币该怎么区分？'],
  ['trading', '兑换时滑点应该怎么看？'],
  ['portfolio', '哪些持仓的成本还不清楚？'],
  ['history', '我最近付了多少网络费？'],
  ['discovery', '筛选代币时该关注哪些指标？'],
  ['tools', '怎么把 SOL 充到当前钱包？'],
  ['risk', '链上技术检查分数怎么看？'],
  ['trading', '预计到账和最少到账有什么区别？'],
  ['staking', '解除 SOL 质押后多久能提取？'],
  ['education', '登录签名和交易签名有什么区别？'],
  ['portfolio', '已实现和未实现盈亏有什么区别？'],
  ['alerts', '价格提醒触发后会自动交易吗？'],
] as const;

export const AUTHENTICATED_FALLBACK_PROMPTS: readonly RecommendedPrompt[] = FALLBACK_TOPICS.map(
  ([category, text], index) => ({
    id: `fallback_${index}`, text, category, chains: ['solana'],
    balance_relevant: ['portfolio', 'history', 'tools'].includes(category),
    personalized: false,
  }),
);

export function fallbackPromptBatch(batch = 0): readonly RecommendedPrompt[] {
  const start = Math.max(0, Math.floor(batch)) * RECOMMENDED_PROMPT_BATCH_SIZE;
  return Array.from({ length: RECOMMENDED_PROMPT_BATCH_SIZE }, (_, index) =>
    AUTHENTICATED_FALLBACK_PROMPTS[(start + index) % AUTHENTICATED_FALLBACK_PROMPTS.length],
  );
}

export function recommendedPromptCategory(category: string): string {
  const labels: Record<string, string> = {
    portfolio: '持仓与盈亏', risk: '风险检查', tools: '钱包与费用',
    history: '交易复盘', discovery: '资产发现', trading: '兑换报价',
    alerts: '价格提醒', staking: 'SOL 质押', memory: '我的偏好', education: '使用指南',
  };
  return labels[category] || '探索 Noa';
}

/** Accept only renderable, uniquely identified prompts from the API. */
export function normalizeRecommendedPrompts(
  value: unknown,
  limit = RECOMMENDED_PROMPT_BATCH_SIZE,
): RecommendedPrompt[] {
  if (!Array.isArray(value)) return [];
  const prompts: RecommendedPrompt[] = [];
  const seen = new Set<string>();
  const seenTexts = new Set<string>();
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') continue;
    const row = raw as Partial<RecommendedPrompt>;
    const id = typeof row.id === 'string' ? row.id.trim() : '';
    const text = typeof row.text === 'string' ? row.text.trim() : '';
    if (!id || !text || seen.has(id) || seenTexts.has(text)) continue;
    seen.add(id);
    seenTexts.add(text);
    prompts.push({
      id,
      text,
      category: typeof row.category === 'string' && row.category.trim()
        ? row.category.trim()
        : 'general',
      chains: Array.isArray(row.chains)
        ? row.chains.filter((chain): chain is string => typeof chain === 'string')
        : null,
      balance_relevant: Boolean(row.balance_relevant),
      personalized: Boolean(row.personalized),
      reason: typeof row.reason === 'string' ? row.reason : undefined,
    });
    if (prompts.length >= Math.max(1, limit)) break;
  }
  return prompts;
}

export function recommendedPromptPresentation(
  state: RecommendedPromptState,
  currentUserId?: string,
): {
  prompts: readonly RecommendedPrompt[];
  title: string;
  subtitle: string;
  isFallback: boolean;
  showRetry: boolean;
} {
  const ownedPrompts = state.ownerId === currentUserId
    ? normalizeRecommendedPrompts(state.prompts)
    : [];
  if (ownedPrompts.length > 0) {
    return {
      prompts: ownedPrompts,
      title: ownedPrompts.some((prompt) => prompt.personalized) ? '为你推荐' : '探索 Noa',
      subtitle: state.status === 'error'
        ? '换一批暂时失败，当前问题仍可使用，请稍后重试'
        : ownedPrompts.some((prompt) => prompt.personalized)
          ? '结合你的钱包与历史对话，探索值得关注的问题'
          : '从持仓、交易和链上风险开始，发现 Noa 能帮你做什么',
      isFallback: false,
      showRetry: state.status === 'error',
    };
  }
  const loading = state.status === 'loading' && state.ownerId === currentUserId;
  const failed = state.status === 'error' && state.ownerId === currentUserId;
  return {
    prompts: fallbackPromptBatch(state.ownerId === currentUserId ? state.fallbackBatch : 0),
    title: loading ? '正在准备个性化推荐' : '先试试这些常用问题',
    subtitle: loading
      ? '正在读取你的钱包与历史，常用问题可以先点'
      : failed
        ? '个性化推荐暂时未加载，常用问题仍可正常使用'
        : '先从常用问题开始，个性化推荐加载后会自动更新',
    isFallback: true,
    showRetry: failed,
  };
}
