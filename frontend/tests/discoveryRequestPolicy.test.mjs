import assert from 'node:assert/strict';
import {
  DISCOVERY_BROWSER_TIMEOUT_MS,
  friendlyDiscoveryError,
} from '../src/lib/discoveryRequestPolicy.ts';

assert.equal(DISCOVERY_BROWSER_TIMEOUT_MS, 8_000);
assert.equal(
  friendlyDiscoveryError(new Error('request aborted'), true),
  '候选资产服务响应超时，请稍后重试。',
);
assert.equal(
  friendlyDiscoveryError({ code: 'UPSTREAM_TIMEOUT', message: 'provider timeout' }),
  '候选资产服务响应超时，请稍后重试。',
);
assert.equal(
  friendlyDiscoveryError({ code: 'UPSTREAM_RATE_LIMITED', message: 'too many requests' }),
  'Jupiter 当前请求较多，请稍后重试。',
);
assert.equal(
  friendlyDiscoveryError(new Error('Jupiter internal provider detail')),
  '候选资产暂时无法加载，请稍后重试。',
  'raw English provider details must not leak into the UI',
);
assert.equal(
  friendlyDiscoveryError(new Error('候选资产数据暂不可用')),
  '候选资产数据暂不可用',
);

console.log('discoveryRequestPolicy: timeout and provider-error cases passed');

