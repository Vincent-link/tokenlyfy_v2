import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

test('wallet-facing actions use the signed session identity, never a switched extension account', async () => {
  const chat = await readFile(new URL('../src/hooks/useChatController.ts', import.meta.url), 'utf8');
  const portfolio = (await Promise.all(['../src/hooks/usePortfolioController.ts', '../src/components/portfolio/PortfolioPositions.tsx'].map(path => readFile(new URL(path, import.meta.url), 'utf8')))).join('\n');
  const syncHook = await readFile(new URL('../src/hooks/useWalletLinkSync.ts', import.meta.url), 'utf8');

  assert.match(chat, /const depositAddress = solanaAddressFromUserId\(userId\)/);
  assert.doesNotMatch(chat, /wallet\.address\s*\|\|\s*solanaAddressFromUserId/);
  assert.match(portfolio, /const depositAddress = solanaAddressFromUserId\(userId\)/);
  assert.match(portfolio, /expectedWalletAddress=\{depositAddress \|\| undefined\}/);
  assert.doesNotMatch(portfolio, /wallet\.address\s*\|\|\s*solanaAddressFromUserId/);
  assert.match(syncHook, /notifySessionInvalidated\('\/wallet\/account-mismatch'\)/);
  assert.match(syncHook, /sessionAddress === walletAddress/);
});

test('chat ignores late stream events and distinguishes manual stop from timeouts', async () => {
  const chat = await readFile(new URL('../src/hooks/useChatController.ts', import.meta.url), 'utf8');

  assert.match(chat, /chatRequestGenerationRef\.current === requestGeneration/);
  assert.match(chat, /controller\.signal\.aborted/);
  assert.match(chat, /first_event_timeout/);
  assert.match(chat, /idle_timeout/);
  assert.match(chat, /total_timeout/);
  assert.match(chat, /ApiRequestAbortedError\('manual'\)/);
});
