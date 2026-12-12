import assert from 'node:assert/strict';
import { toAtomicAmount, maxNativeSwapAmount } from '../src/lib/swapAmount.ts';

assert.equal(toAtomicAmount('3.82', 6), '3820000');
assert.equal(toAtomicAmount('0003.8200', 6), '3820000');
assert.equal(toAtomicAmount('1', 0), '1');

for (const invalid of ['', '0', '0.000000', '-1', '+1', 'abc3.8', '1,000', '1e3', '.5', '1.', '1 2']) {
  assert.throws(() => toAtomicAmount(invalid, 6));
}
assert.throws(() => toAtomicAmount('1.0000001', 6), /最多支持 6 位小数/);

assert.equal(maxNativeSwapAmount('0.019833244', 1493883), '0.018339361');
assert.equal(maxNativeSwapAmount('1.000000001', 1), '1');
assert.equal(maxNativeSwapAmount('0.001493883', 1493883), null);
assert.equal(maxNativeSwapAmount('0.001', 1493883), null);
assert.equal(maxNativeSwapAmount('1', undefined), null);
assert.equal(maxNativeSwapAmount('1', -1), null);
assert.equal(maxNativeSwapAmount('1e5', 1), null);

console.log('swapAmount: strict parsing cases passed');
