import assert from 'node:assert/strict';
import test from 'node:test';
import {
  hasRpcUrlCredentials,
  resolveFrontendRpcUrl,
  resolveFrontendWsUrl,
} from '../src/lib/solanaCluster.ts';

test('resolveFrontendRpcUrl defaults to authenticated backend proxy on same-origin and dev builds', () => {
  assert.equal(
    resolveFrontendRpcUrl({
      configuredRpcUrl: '',
      apiBase: '',
      origin: 'https://noa.example.org',
      isDev: false,
    }),
    'https://noa.example.org/trading/solana/rpc',
  );
  assert.equal(
    resolveFrontendRpcUrl({
      configuredRpcUrl: '',
      apiBase: '/api',
      origin: 'http://127.0.0.1:5173',
      isDev: true,
    }),
    'http://127.0.0.1:5173/api/trading/solana/rpc',
  );
  assert.equal(
    resolveFrontendRpcUrl({
      configuredRpcUrl: '',
      apiBase: 'https://api.noa.example.org/',
      origin: 'https://app.noa.example.org',
    }),
    'https://api.noa.example.org/trading/solana/rpc',
  );
  assert.equal(
    resolveFrontendRpcUrl({
      configuredRpcUrl: 'https://browser-rpc.example.org/solana',
      apiBase: '/api',
      origin: 'https://noa.example.org',
    }),
    'https://browser-rpc.example.org/solana',
  );
  assert.equal(
    resolveFrontendRpcUrl({
      configuredRpcUrl: '',
      apiBase: '',
      origin: '',
      cluster: 'devnet',
    }),
    'https://api.devnet.solana.com',
  );
});

test('resolveFrontendWsUrl derives ws/wss cleanly', () => {
  assert.equal(
    resolveFrontendWsUrl({ configuredRpcUrl: 'https://browser-rpc.example.org/rpc' }),
    'wss://browser-rpc.example.org/rpc',
  );
  assert.equal(
    resolveFrontendWsUrl({ configuredRpcUrl: '', cluster: 'mainnet-beta' }),
    'wss://api.mainnet-beta.solana.com',
  );
});

test('hasRpcUrlCredentials detects userinfo and query keys', () => {
  assert.equal(hasRpcUrlCredentials('https://mainnet.helius-rpc.com/?api-key=secret'), true);
  assert.equal(hasRpcUrlCredentials('https://u:p@rpc.example.org/solana'), true);
  assert.equal(hasRpcUrlCredentials('https://rpc.example.org/solana'), false);
  assert.equal(hasRpcUrlCredentials(''), false);
});
