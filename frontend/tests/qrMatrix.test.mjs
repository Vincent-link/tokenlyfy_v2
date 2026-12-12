import assert from 'node:assert/strict';
import test from 'node:test';
import { encodeQrMatrix, formatInfoBitsForLevelM } from '../src/lib/qrMatrix.ts';

const ISO_LEVEL_M_FORMAT_STRINGS = [
  '101010000010010',
  '101000100100101',
  '101111001111100',
  '101101101001011',
  '100010111111001',
  '100000011001110',
  '100111110010111',
  '100101010100000',
];

test('format info bits match ISO/IEC 18004 Annex C table for EC Level M', () => {
  for (let mask = 0; mask < 8; mask += 1) {
    const bits = formatInfoBitsForLevelM(mask).toString(2).padStart(15, '0');
    assert.equal(bits, ISO_LEVEL_M_FORMAT_STRINGS[mask]);
  }
});

test('encodes canonical Solana addresses into a valid Version 4-M matrix locally', () => {
  const solanaAddress = 'So11111111111111111111111111111111111111112';
  const qr = encodeQrMatrix(solanaAddress);
  assert.equal(qr.version, 4);
  assert.equal(qr.size, 33);
  assert.equal(qr.modules.length, 33);
  assert.ok(qr.modules.every((row) => row.length === 33));
  // Verify top-left 7x7 finder corners & dark module at (size - 8, 8)
  assert.equal(qr.modules[0][0], true);
  assert.equal(qr.modules[0][6], true);
  assert.equal(qr.modules[6][0], true);
  assert.equal(qr.modules[1][1], false);
  assert.equal(qr.modules[3][3], true);
  assert.equal(qr.modules[qr.size - 8][8], true);
});

test('rejects empty payloads', () => {
  assert.throws(() => encodeQrMatrix('   '), /empty/i);
});
