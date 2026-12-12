import assert from 'node:assert/strict';
import { getDiscoveryQuoteAction } from '../src/lib/discoveryQuote.ts';
import { normalizeChatAssets } from '../src/lib/chatAssets.ts';

const solMint = 'So11111111111111111111111111111111111111112';
const jupMint = 'JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN';
const pumpMint = 'pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn';

const sol = getDiscoveryQuoteAction('SOL', solMint);
assert.equal(sol?.label, '预填买入 SOL');
assert.match(sol?.draftMessage ?? '', /买入 SOL/);

const jup = getDiscoveryQuoteAction(' jup ', jupMint);
assert.equal(jup?.label, '预填买入 JUP');
assert.match(jup?.draftMessage ?? '', /买入 JUP/);

const pump = getDiscoveryQuoteAction('PUMP', ` ${pumpMint} `);
assert.equal(pump?.label, '预填买入 PUMP');
assert.deepEqual(pump?.selected_assets, [{ chain: 'solana', symbol: 'PUMP', mint: pumpMint }]);
assert.equal(getDiscoveryQuoteAction('', ''), null);
assert.equal(getDiscoveryQuoteAction('PUMP', 'invalid-mint'), null);
assert.equal(getDiscoveryQuoteAction('', pumpMint), null);

for (const action of [sol, jup, pump]) {
  assert.equal(action.selected_assets.length, 1);
  assert.deepEqual(normalizeChatAssets(action.selected_assets), action.selected_assets);
  assert.match(action.draftMessage, /选择付款资产和数量/);
  assert.doesNotMatch(action.draftMessage, /0\.01|1 USDC|mint:/);
  assert.ok(!action.draftMessage.includes(action.selected_assets[0].mint));
}

console.log('discoveryQuote: explicit buy drafts preserve mints and leave payment asset and amount to the user');
