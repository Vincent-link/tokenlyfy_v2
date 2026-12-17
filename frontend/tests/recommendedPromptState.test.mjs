import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import {
  AUTHENTICATED_FALLBACK_PROMPTS,
  RECOMMENDED_PROMPT_BATCH_SIZE,
  fallbackPromptBatch,
  recommendedPromptCategory,
  normalizeRecommendedPrompts,
  recommendedPromptPresentation,
} from '../src/lib/recommendedPromptState.ts';

const remote = [
  {
    id: 'holding_review_jup',
    text: '分析我持有的 JUP 当前盈亏、流动性和主要风险',
    category: 'portfolio',
    chains: ['solana'],
    balance_relevant: true,
    personalized: true,
  },
];

assert.deepEqual(normalizeRecommendedPrompts(null), []);
assert.deepEqual(normalizeRecommendedPrompts([{ id: '', text: 'bad' }, { id: 'x' }]), []);
assert.deepEqual(
  normalizeRecommendedPrompts([
    ...remote,
    { ...remote[0], text: 'duplicate id' },
    { ...remote[0], id: 'another-id-for-the-same-question' },
    { id: 'balance', text: '查余额' },
  ]).map((row) => row.id),
  ['holding_review_jup', 'balance'],
  'malformed rows and duplicate ids or questions must never reach the UI',
);

{
  const view = recommendedPromptPresentation(
    { ownerId: 'alice', status: 'loading', prompts: [] },
    'alice',
  );
  assert.equal(view.isFallback, true);
  assert.equal(view.showRetry, false);
  assert.equal(view.prompts.length, 10);
  assert.match(view.subtitle, /正在读取/);
  assert.doesNotMatch(view.subtitle, /为你准备了这些问题/);
}

{
  const view = recommendedPromptPresentation(
    { ownerId: 'alice', status: 'ready', prompts: remote },
    'alice',
  );
  assert.equal(view.isFallback, false);
  assert.equal(view.prompts[0].id, 'holding_review_jup');
  assert.match(view.subtitle, /钱包与历史对话/);
}

{
  const view = recommendedPromptPresentation(
    { ownerId: 'alice', status: 'error', prompts: [] },
    'alice',
  );
  assert.equal(view.isFallback, true);
  assert.equal(view.showRetry, true);
  assert.match(view.subtitle, /暂时未加载/);
}

{
  const view = recommendedPromptPresentation(
    { ownerId: 'alice', status: 'ready', prompts: remote },
    'bob',
  );
  assert.equal(view.isFallback, true, 'a previous wallet must not leak its prompts to a new user');
  assert.notEqual(view.prompts[0].id, 'holding_review_jup');
}

{
  const component = (await Promise.all(['../src/hooks/useChatController.ts', '../src/components/chat/ChatWelcome.tsx'].map(path => readFile(new URL(path, import.meta.url), 'utf8')))).join('\n');
  const api = await readFile(new URL('../src/api/prompts.ts', import.meta.url), 'utf8');
  assert.match(component, /if \(!authReady\) return;/);
  assert.match(component, /createTimedAbortController\(RECOMMENDED_PROMPTS_TIMEOUT_MS\)/);
  assert.match(component, /recommendationAbortRef\.current\?\.abort\(/);
  assert.match(component, /recommendationPresentation\.prompts\.map/);
  assert.match(component, /重新加载/);
  assert.match(api, /options\?: \{ signal\?: AbortSignal(?:; locale\?: Locale)? \}/);
  assert.match(api, /options,\s*\n\s*\);/);
}

console.log('recommendedPromptState: fallback, validation, retry and ownership cases passed');


assert.equal(RECOMMENDED_PROMPT_BATCH_SIZE, 10);
assert.ok(AUTHENTICATED_FALLBACK_PROMPTS.length >= 30);
const firstThreeBatches = [0, 1, 2].flatMap((batch) => [...fallbackPromptBatch(batch)]);
assert.equal(firstThreeBatches.length, 30);
assert.equal(new Set(firstThreeBatches.map((prompt) => prompt.text)).size, 30,
  'the first three fallback batches should show different questions');
assert.equal(normalizeRecommendedPrompts(firstThreeBatches).length, 10,
  'a large API pool should display one batch of ten');
assert.equal(recommendedPromptCategory('portfolio'), '持仓与盈亏');
assert.equal(recommendedPromptCategory('unknown'), '探索 Noa');
{
  const refreshing = recommendedPromptPresentation({ ownerId: 'alice', status: 'loading', prompts: remote }, 'alice');
  assert.equal(refreshing.prompts[0].id, 'holding_review_jup', 'keep current questions while refreshing');
  const failed = recommendedPromptPresentation({ ownerId: 'alice', status: 'error', prompts: remote }, 'alice');
  assert.equal(failed.prompts[0].id, 'holding_review_jup');
  assert.equal(failed.showRetry, true);
  assert.match(failed.subtitle, /换一批暂时失败/);
  const generic = recommendedPromptPresentation({ ownerId: 'alice', status: 'ready', prompts: [...fallbackPromptBatch()] }, 'alice');
  assert.doesNotMatch(generic.subtitle, /根据你的钱包|结合你的钱包/);
}
