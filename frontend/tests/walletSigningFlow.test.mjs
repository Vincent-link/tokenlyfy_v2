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

test('browser authentication uses HttpOnly cookies instead of localStorage bearer tokens', async () => {
  const client = await readFile(new URL('../src/api/client.ts', import.meta.url), 'utf8');
  const login = await readFile(new URL('../src/hooks/useWeb3Login.ts', import.meta.url), 'utf8');
  const storage = await readFile(new URL('../src/lib/walletAuthStorage.ts', import.meta.url), 'utf8');

  assert.doesNotMatch(client, /Authorization:\s*`Bearer/);
  assert.doesNotMatch(client, /localStorage/);
  const fetchCount = (client.match(/fetch\(/g) || []).length;
  assert.ok(fetchCount > 0);
  assert.equal(
    (client.match(/credentials:\s*'include'/g) || []).length,
    fetchCount,
    'every shared API request must send the HttpOnly session cookie',
  );
  assert.doesNotMatch(login, /setStoredAuthToken/);
  assert.doesNotMatch(login, /auth_token/);
  assert.doesNotMatch(storage, /export function (get|set)StoredAuthToken/);
});

test('token inventory is rendered before recent activity', async () => {
  const source = await readFile(new URL('../src/components/Portfolio.tsx', import.meta.url), 'utf8');
  const activity = source.lastIndexOf('<PortfolioActivitySection');
  const tokens = source.indexOf('<PortfolioTokens');

  assert.ok(activity >= 0, 'activity section should be rendered');
  assert.ok(tokens >= 0, 'token section should be rendered');
  assert.ok(tokens < activity, 'token inventory should appear before recent activity');
});

test('recent activity renders a responsive transaction feed with diagnostics and polished controls', async () => {
  const source = await readFile(new URL('../src/components/portfolio/PortfolioActivitySection.tsx', import.meta.url), 'utf8');
  const css = await readFile(new URL('../src/styles/portfolio.css', import.meta.url), 'utf8');

  assert.match(source, /portfolio-activity-list-row/);
  assert.match(source, /portfolio-activity-icon/);
  assert.match(source, /portfolio-activity-footer/);
  assert.match(source, /data-rendered-count=\{displayedActivities\.length\}/);
  assert.match(source, /'查看链上交易'/);
  assert.match(css, /\.portfolio-activity-list-row\s*\{[\s\S]*?min-height:\s*72px/);
  assert.match(css, /\.portfolio-activity-more,[\s\S]*?border-radius:\s*9px/);
  assert.match(css, /@media \(max-width:\s*700px\)[\s\S]*?grid-template-columns:\s*36px minmax\(0, 1fr\)/);
});
