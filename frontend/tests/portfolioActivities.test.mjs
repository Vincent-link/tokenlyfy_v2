import assert from 'node:assert/strict';
import test from 'node:test';
import {
  mergeWalletActivities,
  selectWalletActivities,
} from '../src/lib/portfolioActivities.ts';

function makeActivity(index, source = 'external') {
  return {
    id: `activity-${index}`,
    type: 'Swap',
    detail: `activity ${index}`,
    status: 'Success',
    signature: `signature-${index}`,
    explorer_url: `https://solscan.io/tx/signature-${index}`,
    source,
  };
}

test('collapsed recent activity keeps the first five rows from a 50-row response', () => {
  const activities = Array.from({ length: 50 }, (_, index) => makeActivity(index));
  const result = selectWalletActivities(activities, 'all', false);

  assert.equal(result.visible.length, 50);
  assert.equal(result.displayed.length, 5);
  assert.deepEqual(result.displayed.map((row) => row.id), [
    'activity-0',
    'activity-1',
    'activity-2',
    'activity-3',
    'activity-4',
  ]);
});

test('expanded activity returns all filtered rows and keeps source attribution', () => {
  const activities = [
    makeActivity(1, 'noa_assisted'),
    makeActivity(2, 'external'),
    makeActivity(3, 'imported'),
  ];

  assert.deepEqual(
    selectWalletActivities(activities, 'noa', true).displayed.map((row) => row.id),
    ['activity-1'],
  );
  assert.deepEqual(
    selectWalletActivities(activities, 'external', true).displayed.map((row) => row.id),
    ['activity-2', 'activity-3'],
  );
});

test('a positive collapse limit never turns a non-empty response into an empty view', () => {
  const result = selectWalletActivities([makeActivity(1)], 'all', false, 5);
  assert.equal(result.displayed.length, 1);
});

test('activity pages append without duplicating refreshed signatures', () => {
  const current = [
    { ...makeActivity(1), block_time: 100 },
    { ...makeActivity(2), block_time: 90 },
  ];
  const incoming = [
    { ...makeActivity(2), detail: 'refreshed activity 2', block_time: 110 },
    { ...makeActivity(3), block_time: 105 },
  ];

  const merged = mergeWalletActivities(current, incoming);

  assert.deepEqual(merged.map((row) => row.id), [
    'activity-2',
    'activity-3',
    'activity-1',
  ]);
  assert.equal(merged[0].detail, 'refreshed activity 2');
});

test('activities fall back to ISO time and keep missing-time rows stable', () => {
  const current = [
    { ...makeActivity(1), time: null },
    { ...makeActivity(2), time: '2026-09-20T08:00:00Z' },
    { ...makeActivity(3), time: null },
  ];
  const incoming = [
    { ...makeActivity(4), time: '2026-09-21T08:00:00Z' },
    { ...makeActivity(1), detail: 'authoritative refresh', time: null },
  ];

  const merged = mergeWalletActivities(current, incoming);

  assert.deepEqual(merged.map((row) => row.id), [
    'activity-4',
    'activity-2',
    'activity-1',
    'activity-3',
  ]);
  assert.equal(merged[2].detail, 'authoritative refresh');
});
