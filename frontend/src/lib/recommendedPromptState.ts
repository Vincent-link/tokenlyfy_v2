import type { RecommendedPrompt } from '../api/prompts';
import { getLocale, type Locale } from '../i18n/index.ts';

export type RecommendedPromptStatus = 'idle' | 'loading' | 'ready' | 'error';

export interface RecommendedPromptState {
  ownerId?: string;
  locale?: Locale;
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
  ['portfolio', '显示我的持仓和总余额', 'Show my portfolio and total balance'],
  ['history', '帮我复盘最近的交易', 'Review my recent on-chain trades'],
  ['risk', '我的持仓是不是太集中了？', 'Is my portfolio overly concentrated?'],
  ['discovery', '找找流动性较好的 Solana 代币', 'Find Solana tokens with deep liquidity'],
  ['trading', '我想兑换代币，先看报价', 'I want to swap tokens — show a quote first'],
  ['alerts', '帮我设置一个价格提醒', 'Set up a price alert for me'],
  ['portfolio', '我的盈亏还有哪些成本没算上？', 'Which holdings are missing cost basis?'],
  ['tools', '我的 SOL 够付网络费吗？', 'Do I have enough SOL for network fees?'],
  ['history', '最近有没有没完成的交易？', 'Do I have any pending or incomplete swaps?'],
  ['risk', '帮我检查持仓代币的风险', 'Audit risk across my token holdings'],
  ['portfolio', '看看我最大的几笔持仓', 'Show my largest token positions'],
  ['trading', '小额兑换，费用划算吗？', 'Is a small swap worth it after fees?'],
  ['staking', '查看我的 SOL 质押状态', 'Check my SOL staking positions'],
  ['tools', '查一下钱包可用余额', 'Check my available wallet balance'],
  ['discovery', '对比 SOL 和 JUP 的流动性与风险', 'Compare SOL and JUP liquidity & risk'],
  ['history', '哪些交易是通过 Noa 完成的？', 'Which trades were executed through Noa?'],
  ['portfolio', '账面盈利扣掉费用还剩多少？', 'What is my net PnL after fees?'],
  ['alerts', '查看我设置的价格提醒', 'Show my active price alerts'],
  ['risk', '同名代币该怎么区分？', 'How do I tell duplicate token tickers apart?'],
  ['trading', '兑换时滑点应该怎么看？', 'How should I evaluate swap slippage?'],
  ['portfolio', '哪些持仓的成本还不清楚？', 'Which holdings have unknown cost basis?'],
  ['history', '我最近付了多少网络费？', 'How much have I spent on network fees recently?'],
  ['discovery', '筛选代币时该关注哪些指标？', 'What metrics matter when screening Solana tokens?'],
  ['tools', '怎么把 SOL 充到当前钱包？', 'How do I deposit SOL into this wallet?'],
  ['risk', '检查 BONK 的链上权限和流动性', 'Check BONK on-chain authorities & liquidity'],
  ['trading', '预计到账和最少到账有什么区别？', 'What is the difference between expected and minimum received?'],
  ['staking', '解除 SOL 质押后多久能提取？', 'How long does SOL unstaking take to withdraw?'],
  ['education', '登录签名和交易签名有什么区别？', 'How is a sign-in signature different from a transaction signature?'],
  ['portfolio', '已实现和未实现盈亏有什么区别？', 'What is the difference between realized and unrealized PnL?'],
  ['alerts', '价格提醒触发后会自动交易吗？', 'Do price alerts execute trades automatically?'],
] as const;

export const AUTHENTICATED_FALLBACK_PROMPTS: readonly RecommendedPrompt[] = FALLBACK_TOPICS.map(
  ([category, text], index) => ({
    id: `fallback_${index}`,
    text,
    category,
    chains: ['solana'],
    balance_relevant: ['portfolio', 'history', 'tools'].includes(category),
    personalized: false,
  }),
);

export const AUTHENTICATED_FALLBACK_PROMPTS_EN: readonly RecommendedPrompt[] = FALLBACK_TOPICS.map(
  ([category, _zh, text], index) => ({
    id: `fallback_${index}`,
    text,
    category,
    chains: ['solana'],
    balance_relevant: ['portfolio', 'history', 'tools'].includes(category),
    personalized: false,
  }),
);

export function fallbackPromptBatch(
  batch = 0,
  locale: Locale = getLocale(),
): readonly RecommendedPrompt[] {
  const pool = locale === 'en' ? AUTHENTICATED_FALLBACK_PROMPTS_EN : AUTHENTICATED_FALLBACK_PROMPTS;
  const start = Math.max(0, Math.floor(batch)) * RECOMMENDED_PROMPT_BATCH_SIZE;
  return Array.from({ length: RECOMMENDED_PROMPT_BATCH_SIZE }, (_, index) =>
    pool[(start + index) % pool.length],
  );
}

export function recommendedPromptCategory(category: string, locale: Locale = getLocale()): string {
  if (locale === 'en') {
    const labels: Record<string, string> = {
      portfolio: 'Portfolio & PnL',
      risk: 'Risk Checks',
      tools: 'Wallet & Fees',
      history: 'Trade Review',
      discovery: 'Discovery',
      trading: 'Swap Quotes',
      alerts: 'Price Alerts',
      staking: 'SOL Staking',
      memory: 'Preferences',
      education: 'Guide',
    };
    return labels[category] || 'Explore Noa';
  }
  const labels: Record<string, string> = {
    portfolio: '持仓与盈亏',
    risk: '风险检查',
    tools: '钱包与费用',
    history: '交易复盘',
    discovery: '资产发现',
    trading: '兑换报价',
    alerts: '价格提醒',
    staking: 'SOL 质押',
    memory: '我的偏好',
    education: '使用指南',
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

const CJK_RE = /[\u3400-\u9fff]/;

export function recommendedPromptPresentation(
  state: RecommendedPromptState,
  currentUserId?: string,
  locale: Locale = getLocale(),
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
  const useEnglishFallbackForCjk =
    locale === 'en' && ownedPrompts.length > 0 && ownedPrompts.every((p) => CJK_RE.test(p.text));

  if (ownedPrompts.length > 0 && !useEnglishFallbackForCjk) {
    const personalized = ownedPrompts.some((prompt) => prompt.personalized);
    if (locale === 'en') {
      return {
        prompts: ownedPrompts,
        title: personalized ? 'Recommended for You' : 'Explore Noa',
        subtitle: state.status === 'error'
          ? 'Could not refresh suggestions; current prompts are still ready to use.'
          : personalized
            ? 'Tailored from your Solana wallet and recent chats.'
            : 'Start with portfolio checks, quotes, and on-chain risk audits.',
        isFallback: false,
        showRetry: state.status === 'error',
      };
    }
    return {
      prompts: ownedPrompts,
      title: personalized ? '为你推荐' : '探索 Noa',
      subtitle: state.status === 'error'
        ? '换一批暂时失败，当前问题仍可使用，请稍后重试'
        : personalized
          ? '结合你的钱包与历史对话，探索值得关注的问题'
          : '从持仓、交易和链上风险开始，发现 Noa 能帮你做什么',
      isFallback: false,
      showRetry: state.status === 'error',
    };
  }
  const loading = state.status === 'loading' && state.ownerId === currentUserId;
  const failed = state.status === 'error' && state.ownerId === currentUserId;
  const batchPrompts = fallbackPromptBatch(
    state.ownerId === currentUserId ? state.fallbackBatch : 0,
    locale,
  );
  if (locale === 'en') {
    return {
      prompts: batchPrompts,
      title: loading ? 'Preparing personalized suggestions' : 'Try These Popular Prompts',
      subtitle: loading
        ? 'Syncing your wallet and history — you can click any prompt right away.'
        : failed
          ? 'Personalized suggestions are temporarily unavailable; starter prompts remain ready.'
          : 'Explore portfolio balances, swap quotes, and Solana execution audits.',
      isFallback: true,
      showRetry: failed,
    };
  }
  return {
    prompts: batchPrompts,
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
