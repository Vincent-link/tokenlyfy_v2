import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { requestWalletSignature } from '../src/api/walletSigningFlow.ts';

globalThis.window = {
  setTimeout,
  clearTimeout,
};

test('wallet signature request starts synchronously in the click stack', async () => {
  let called = false;
  const promise = requestWalletSignature(() => {
    called = true;
    return Promise.resolve('signed');
  }, 50);

  assert.equal(called, true);
  assert.equal(await promise, 'signed');
});

test('wallet signature wait times out and ignores a late wallet result', async () => {
  let resolveWallet;
  const walletResult = new Promise((resolve) => {
    resolveWallet = resolve;
  });
  const promise = requestWalletSignature(() => walletResult, 5);

  await assert.rejects(promise, /WALLET_SIGNATURE_TIMEOUT/);
  resolveWallet('late signature');
  await new Promise((resolve) => setTimeout(resolve, 10));
});

test('wallet rejection is returned without waiting for the timeout', async () => {
  await assert.rejects(
    requestWalletSignature(() => Promise.reject(new Error('User rejected the request')), 100),
    /User rejected/,
  );
});

test('recent activity is rendered before the long token inventory', async () => {
  const source = await readFile(new URL('../src/components/Portfolio.tsx', import.meta.url), 'utf8');
  const activity = source.lastIndexOf('<PortfolioActivitySection');
  const tokens = source.indexOf('代币（{tokenRows.length}）');

  assert.ok(activity >= 0, 'activity section should be rendered');
  assert.ok(tokens >= 0, 'token section should be rendered');
  assert.ok(activity < tokens, 'recent activity should appear before the full token inventory');
});

test('recent activity renders a non-collapsing list with diagnostics and a safe fallback label', async () => {
  const source = await readFile(new URL('../src/components/Portfolio.tsx', import.meta.url), 'utf8');
  const css = await readFile(new URL('../src/App.css', import.meta.url), 'utf8');

  assert.match(source, /portfolio-activity-list-row/);
  assert.match(source, /data-rendered-count=\{displayedActivities\.length\}/);
  assert.match(source, /'查看链上交易'/);
  assert.match(css, /\.portfolio-activity-list-row\s*\{[\s\S]*?min-height:\s*54px/);
});
