import assert from 'node:assert/strict';
import {
  isNearScrollBottom,
  relativeSyncLabel,
} from '../src/lib/chatViewport.ts';

assert.equal(
  isNearScrollBottom({ scrollHeight: 1000, scrollTop: 820, clientHeight: 100 }),
  true,
  '距离底部 80px 时应继续跟随',
);
assert.equal(
  isNearScrollBottom({ scrollHeight: 1000, scrollTop: 700, clientHeight: 100 }),
  false,
  '用户向上阅读时应停止跟随',
);
assert.equal(
  isNearScrollBottom({ scrollHeight: 100, scrollTop: 0, clientHeight: 200 }),
  true,
  '内容不足一屏时视为处于底部',
);

const now = Date.parse('2026-08-09T12:00:00.000Z');
assert.equal(relativeSyncLabel('2026-08-09T11:59:40.000Z', now), '刚刚同步');
assert.equal(relativeSyncLabel('2026-08-09T11:43:00.000Z', now), '17 分钟前同步');
assert.equal(relativeSyncLabel('2026-08-09T09:00:00.000Z', now), '3 小时前同步');
assert.equal(relativeSyncLabel(null, now), '尚未同步');

console.log('chatViewport: 7 cases passed');
