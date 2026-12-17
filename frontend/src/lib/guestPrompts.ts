import { getLocale, type Locale } from '../i18n/index.ts';

/** 访客示例问题（未登录首页） */
export const GUEST_EXAMPLE_PROMPTS: string[] = [
  '显示我的持仓和总余额',
  '对比 SOL 和 JUP 的流动性与风险',
  '检查 BONK 的链上权限和流动性',
  '我想兑换代币，先看报价',
  '找几个高流动性且关闭增发权限的币',
  '帮我复盘最近的交易',
  '我的持仓真的赚到钱了吗？',
  '帮我设置一个价格提醒',
  '我的 SOL 够付网络费吗？',
  '怎么把 SOL 充到当前钱包？',
];

export const GUEST_EXAMPLE_PROMPTS_EN: string[] = [
  'Show my portfolio and total balance',
  'Compare SOL and JUP liquidity & risk',
  'Check BONK on-chain authorities & liquidity',
  'I want to swap tokens — show a quote first',
  'Find liquid Solana tokens with mint revoked',
  'Review my recent on-chain trades',
  'Am I actually in profit after fees?',
  'Set a price alert for SOL',
  'Do I have enough SOL for network fees?',
  'How do I deposit SOL into this wallet?',
];

export function getGuestExamplePrompts(locale: Locale = getLocale()): string[] {
  return locale === 'en' ? GUEST_EXAMPLE_PROMPTS_EN : GUEST_EXAMPLE_PROMPTS;
}
