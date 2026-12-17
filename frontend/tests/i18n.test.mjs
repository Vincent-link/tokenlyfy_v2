import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getLocale,
  normalizeLocale,
  pickText,
  setLocale,
  toggleLocale,
} from '../src/i18n/index.ts';
import {
  formatPoolAge,
  localizeAuditFinding,
  localizePreset,
  localizeTokenDisplayName,
  sourceModeLabel,
  verdictPresentation,
} from '../src/lib/executionAuditPresenter.ts';
import { buildErrorPresentation } from '../src/lib/errorPresentation.ts';
import { getDiscoveryQuoteAction, localizeDiscoveryRiskText } from '../src/lib/discoveryQuote.ts';
import { getGuestExamplePrompts } from '../src/lib/guestPrompts.ts';
import { buildPortfolioPnlPresentation } from '../src/lib/portfolioPnl.ts';
import { recommendedPromptPresentation } from '../src/lib/recommendedPromptState.ts';
import { RECOMMENDED_SOLANA_WALLETS, getWalletInstallCopy } from '../src/lib/walletInstallGuide.ts';

test('i18n store defaults to zh and switches cleanly between zh and en', () => {
  setLocale('zh');
  assert.equal(getLocale(), 'zh');
  assert.equal(normalizeLocale('en-US'), 'en');
  assert.equal(normalizeLocale('zh-CN'), 'zh');
  assert.equal(normalizeLocale(undefined), 'zh');
  assert.equal(pickText('中文', 'English'), '中文');

  assert.equal(toggleLocale(), 'en');
  assert.equal(getLocale(), 'en');
  assert.equal(pickText('中文', 'English'), 'English');

  // Restore default locale so sibling tests stay unaffected.
  setLocale('zh');
  assert.equal(getLocale(), 'zh');
});

test('execution audit presenter supports full zh and en localization', () => {
  assert.match(verdictPresentation('pass', 'zh').badgeText, /放行/);
  assert.match(verdictPresentation('caution', 'zh').badgeText, /谨慎/);
  assert.match(verdictPresentation('block', 'zh').badgeText, /阻断/);
  assert.match(verdictPresentation('block', 'en').badgeText, /BLOCK/);

  assert.equal(formatPoolAge(4.2, 'zh'), '4.2 小时');
  assert.equal(formatPoolAge(72, 'zh'), '3.0 天');
  assert.equal(sourceModeLabel('offline_replay', 'zh'), '确定性离线复现样本');
  assert.equal(localizeTokenDisplayName('Thin-Pool Long-Tail Demo Token', 'zh'), '薄池长尾演示代币');

  const zhPreset = localizePreset(
    {
      id: 'thin_pool_trap_replay',
      label: 'Thin-Pool Rug Trap (Deterministic BLOCK)',
      description: 'Offline replay',
      input_mint: 'So11111111111111111111111111111111111111112',
      output_mint: '7TrapThinPoo11111111111111111111111111111111',
      amount: '15',
      scenario: 'thin_pool_trap',
      expected_verdict: 'block',
    },
    'zh',
  );
  assert.match(zhPreset.label, /薄池跑路陷阱/);

  assert.equal(
    localizeAuditFinding(
      'Ultra-thin top pool reserve ($9,200 < $15,000 threshold): severe slippage and rug risk.',
      'zh',
    ),
    '头号池储备极薄（$9,200 < $15,000 红线）：存在严重滑点与撤池跑路风险。',
  );
  assert.equal(
    localizeAuditFinding(
      'Order size ($2,400) is 26.09% of top pool depth (>= 5% hard cap).',
      'zh',
    ),
    '下单金额（$2,400）占头号池深度的 26.09%（已达到 >= 5% 硬上限）。',
  );
  assert.equal(
    localizeAuditFinding(
      'Adverse execution deviation: Jupiter quote is +612.0 bps worse than CoinGecko reference (>= 400 bps limit).',
      'zh',
    ),
    '报价严重不利：Jupiter 报价劣于 CoinGecko 参考价 +612.0 bps（超过 400 bps 硬上限）。',
  );
  assert.equal(
    localizeAuditFinding('Mint authority revoked.', 'zh'),
    '增发权限已撤销（Mint Authority 已放弃）。',
  );
  assert.equal(
    localizeAuditFinding('Mint authority revoked.', 'en'),
    'Mint authority revoked.',
  );
});

test('project-wide helpers produce localized zh and en copy', () => {
  assert.match(buildErrorPresentation(new Error('boom'), false, 'en').title, /unavailable/i);
  assert.match(buildErrorPresentation(new Error('boom'), false, 'zh').title, /暂时无法显示/);

  const enQuote = getDiscoveryQuoteAction('BONK', 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263', 'en');
  assert.equal(enQuote?.label, 'Quote Buy BONK');
  assert.equal(localizeDiscoveryRiskText('Jupiter verified 标签', 'en'), 'Jupiter verified token');
  assert.equal(localizeDiscoveryRiskText('头部持仓集中度较低（23.8%）', 'en'), 'Low top-holder concentration (23.8%)');
  assert.equal(localizeDiscoveryRiskText('已有约 120 天链上交易历史', 'en'), '~120 days of on-chain trading history');
  assert.equal(localizeDiscoveryRiskText('24h 交易量约 $1,746,836,093', 'en'), '24h volume ~$1,746,836,093');
  assert.equal(localizeDiscoveryRiskText('增发权限已关闭', 'zh'), '增发权限已关闭');

  assert.equal(getGuestExamplePrompts('en').length, getGuestExamplePrompts('zh').length);
  assert.doesNotMatch(getGuestExamplePrompts('en')[0], /[\u3400-\u9fff]/);

  const enPrompts = recommendedPromptPresentation(
    {
      ownerId: 'u1',
      status: 'ready',
      prompts: [
        {
          id: 'p1',
          text: '显示我的持仓和总余额',
          category: 'portfolio',
          chains: ['solana'],
          balance_relevant: true,
          personalized: true,
        },
      ],
    },
    'u1',
    'en',
  );
  assert.doesNotMatch(enPrompts.title, /[\u3400-\u9fff]/);
  assert.doesNotMatch(enPrompts.prompts[0].text, /[\u3400-\u9fff]/);

  assert.equal(getWalletInstallCopy(RECOMMENDED_SOLANA_WALLETS[0], 'en').badge, 'Recommended');
  assert.match(buildPortfolioPnlPresentation(null, 'en').netLabel, /Net PnL/i);
});
