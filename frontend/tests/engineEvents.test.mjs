import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { appendEngineEvent, engineProgressSteps } from '../src/lib/engineEvents.ts';

const run_id = 'a'.repeat(32);
const call_id = 'b'.repeat(20);
let events = [];
const add = (type, sequence, extra = {}) => {
  events = appendEngineEvent(events, { type, sequence, run_id, ...extra });
};
add('run_started', 1, { reasoning: 'secret' });
add('tool_started', 2, { tool_name: 'get_balance', call_id });
assert.deepEqual(engineProgressSteps(['钱包余额工具 · 读取余额'], events), ['钱包余额工具 · 正在查询']);
add('tool_completed', 3, { tool_name: 'get_balance', call_id, status: 'timeout', elapsed_ms: 2000 });
assert.deepEqual(engineProgressSteps(['准备查询', '钱包余额工具 · 读取余额', '生成回答'], events), [
  '准备查询', '钱包余额工具 · 查询超时（2.0 秒）', '生成回答',
]);
add('run_completed', 4);
const saved = events;
add('tool_completed', 5, { tool_name: 'get_balance', call_id, status: 'success' });
assert.equal(events, saved);
assert.equal(JSON.stringify(events).includes('secret'), false);
assert.equal(appendEngineEvent([], { type: 'run_started', run_id, sequence: NaN }).length, 0);
assert.equal(appendEngineEvent([], { type: 'tool_completed', run_id, sequence: 1,
  call_id: 'raw secret', status: 'success' }).length, 0);
assert.equal(appendEngineEvent(saved.slice(0, 1), { type: 'run_started', run_id: 'c'.repeat(32), sequence: 2 }).length, 1);
assert.deepEqual(engineProgressSteps(['旧版执行步骤'], []), ['旧版执行步骤']);
let incomplete = appendEngineEvent([], { type: 'tool_started', run_id, sequence: 1, call_id, tool_name: 'get_balance' });
incomplete = appendEngineEvent(incomplete, { type: 'run_cancelled', run_id, sequence: 2 });
assert.deepEqual(engineProgressSteps([], incomplete), ['钱包余额工具 · 结果尚未确认']);

// A new submission must discard the prior run, not relax cross-run/late-event
// rejection. Keep every UI lifecycle reset paired with its execution state.
const chatSource = readFileSync(new URL('../src/hooks/useChatController.ts', import.meta.url), 'utf8');
const resets = [...chatSource.matchAll(/setProgressSteps\(\[\]\);/g)];
assert.ok(resets.length >= 5);
for (const reset of resets) {
  assert.match(chatSource.slice(reset.index + reset[0].length), /^\s*setEngineEvents\(\[\]\);/);
}
const nextRun = 'c'.repeat(32);
const secondStarted = appendEngineEvent([], { type: 'run_started', run_id: nextRun, sequence: 1 });
const secondQuery = appendEngineEvent(secondStarted, {
  type: 'tool_started', run_id: nextRun, sequence: 2, tool_name: 'get_balance', call_id,
});
assert.deepEqual(engineProgressSteps([], secondQuery), ['钱包余额工具 · 正在查询']);
assert.equal(appendEngineEvent(secondQuery, saved[2]), secondQuery, 'late first-run events remain rejected');
// Malformed non-string or blank status steps must never throw during split(' · ')
assert.deepEqual(
  engineProgressSteps([undefined, null, '', '   ', '钱包余额工具 · 读取余额'], secondQuery),
  ['钱包余额工具 · 正在查询'],
);
assert.deepEqual(
  engineProgressSteps(['Session Context', '钱包余额工具 · 读取余额', 'Result Verification'], secondQuery, 'en'),
  ['Session Context', 'Wallet Balance Tool · Querying', 'Result Verification'],
);
assert.deepEqual(
  engineProgressSteps(['Session Context', 'Wallet Balance Tool · Fetching'], events, 'en'),
  ['Session Context', 'Wallet Balance Tool · Timed out (2.0s)'],
);
console.log('engineEvents tests passed');
