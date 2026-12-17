import assert from 'node:assert/strict';
import test from 'node:test';
import { isSafeExternalUrl } from '../src/lib/safeExternalUrl.ts';

test('isSafeExternalUrl allows safe http/https URLs and enforces requireHttps', () => {
  assert.equal(isSafeExternalUrl('https://solscan.io/tx/abc'), 'https://solscan.io/tx/abc');
  assert.equal(isSafeExternalUrl('  https://jup.ag/swap?input=SOL  '), 'https://jup.ag/swap?input=SOL');
  assert.equal(isSafeExternalUrl('http://localhost:5173/chat'), 'http://localhost:5173/chat');
  assert.equal(isSafeExternalUrl('http://solscan.io/tx/abc', { requireHttps: true }), null);
  assert.equal(isSafeExternalUrl('https://solscan.io/tx/abc', { requireHttps: true }), 'https://solscan.io/tx/abc');
});

test('isSafeExternalUrl blocks dangerous schemes, protocol-relative paths, and credentials', () => {
  assert.equal(isSafeExternalUrl('javascript:alert(1)'), null);
  assert.equal(isSafeExternalUrl('  JaVaScRiPt:alert(1)'), null);
  assert.equal(isSafeExternalUrl('data:text/html,<script>alert(1)</script>'), null);
  assert.equal(isSafeExternalUrl('vbscript:msgbox(1)'), null);
  assert.equal(isSafeExternalUrl('//evil.example/phish'), null);
  assert.equal(isSafeExternalUrl('https://user:pass@solscan.io/tx/abc'), null);
  assert.equal(isSafeExternalUrl('https://token@solscan.io/tx/abc'), null);
  assert.equal(isSafeExternalUrl(''), null);
  assert.equal(isSafeExternalUrl(null), null);
});
