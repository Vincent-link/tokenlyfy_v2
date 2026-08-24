import assert from 'node:assert/strict';
import { getDiscoveryQuoteAction } from '../src/lib/discoveryQuote.ts';

const sol = getDiscoveryQuoteAction('SOL', 'sol-mint');
assert.equal(sol?.label, '预填 1 USDC → SOL 报价');
assert.match(sol?.draftMessage ?? '', /1 USDC 兑换 SOL/);
assert.doesNotMatch(sol?.draftMessage ?? '', /SOL 兑换 SOL/);

const jup = getDiscoveryQuoteAction('jup', 'jup-mint');
assert.equal(jup?.label, '预填 0.01 SOL → JUP 报价');
assert.match(jup?.draftMessage ?? '', /0\.01 SOL 兑换 JUP/);

const bonk = getDiscoveryQuoteAction('BONK', 'bonk-mint');
assert.equal(bonk?.label, '预填 0.01 SOL → BONK 报价');
assert.match(bonk?.draftMessage ?? '', /mint: bonk-mint/);

assert.equal(getDiscoveryQuoteAction('CATE', 'cate-mint')?.label, '预填 0.01 SOL → CATE 报价');
assert.equal(getDiscoveryQuoteAction('', ''), null);

console.log('discoveryQuote: 5 cases passed');
