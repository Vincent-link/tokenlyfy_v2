import assert from 'node:assert/strict';
import test from 'node:test';
import {
  RECOMMENDED_SOLANA_WALLETS,
  WALLET_INSTALL_STEPS,
  buildPhantomBrowseUrl,
  detectClientEnvironment,
} from '../src/lib/walletInstallGuide.ts';

test('recommended wallets use official HTTPS download links', () => {
  assert.ok(RECOMMENDED_SOLANA_WALLETS.length >= 2);
  assert.equal(RECOMMENDED_SOLANA_WALLETS[0].id, 'phantom');
  for (const wallet of RECOMMENDED_SOLANA_WALLETS) {
    const parsed = new URL(wallet.installUrl);
    assert.equal(parsed.protocol, 'https:');
    assert.equal(parsed.hostname, wallet.domainLabel);
  }
  assert.equal(WALLET_INSTALL_STEPS.length, 3);
});

test('detectClientEnvironment identifies desktop browsers and mobile devices', () => {
  assert.deepEqual(
    detectClientEnvironment('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'),
    { isMobile: false, browserLabel: 'Chrome', isDesktopSafari: false },
  );
  assert.deepEqual(
    detectClientEnvironment('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.1 Safari/605.1.15'),
    { isMobile: false, browserLabel: 'Safari', isDesktopSafari: true },
  );
  assert.deepEqual(
    detectClientEnvironment('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 Version/18.1 Mobile/15E148 Safari/604.1'),
    { isMobile: true, browserLabel: 'Safari', isDesktopSafari: false },
  );
  assert.deepEqual(
    detectClientEnvironment('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0'),
    { isMobile: false, browserLabel: 'Edge', isDesktopSafari: false },
  );
  assert.deepEqual(
    detectClientEnvironment('Mozilla/5.0 (Macintosh) Chrome/131.0.0.0 Safari/537.36', true),
    { isMobile: false, browserLabel: 'Brave', isDesktopSafari: false },
  );
});

test('buildPhantomBrowseUrl only allows public HTTPS origins', () => {
  assert.equal(buildPhantomBrowseUrl('http://127.0.0.1:5173/login'), null);
  assert.equal(buildPhantomBrowseUrl('http://localhost:5173/login'), null);
  assert.equal(buildPhantomBrowseUrl('https://localhost:5173/login'), null);
  assert.equal(buildPhantomBrowseUrl('not-a-url'), null);
  assert.equal(
    buildPhantomBrowseUrl('https://noa.example.com/login?from=%2Fchat'),
    'https://phantom.app/ul/browse/https%3A%2F%2Fnoa.example.com%2Flogin%3Ffrom%3D%252Fchat?ref=https%3A%2F%2Fnoa.example.com',
  );
});
