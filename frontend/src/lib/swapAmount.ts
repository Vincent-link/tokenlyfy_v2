/** 将用户输入的十进制数量无损转换为 token 原子单位。 */
export function toAtomicAmount(human: string, decimals: number): string {
  const clean = human.trim();
  if (!Number.isInteger(decimals) || decimals < 0 || decimals > 18) {
    throw new Error('资产精度无效');
  }
  if (!/^\d+(?:\.\d+)?$/.test(clean)) {
    throw new Error('请输入有效的正数金额，不支持逗号、符号或科学计数法');
  }
  const [whole, fraction = ''] = clean.split('.');
  if (fraction.length > decimals) {
    throw new Error(`金额最多支持 ${decimals} 位小数`);
  }
  const atomic = `${whole}${fraction.padEnd(decimals, '0')}`.replace(/^0+/, '') || '0';
  if (atomic === '0') throw new Error('交易金额必须大于 0');
  return atomic;
}

/** Reserve the reviewed up-front SOL cost; rent refunded later cannot fund setup. */
export function maxNativeSwapAmount(available: string | null, reserveLamports: number | undefined): string | null {
  if (available == null || !Number.isSafeInteger(reserveLamports) || reserveLamports! <= 0) return null;
  try {
    const remaining = BigInt(toAtomicAmount(available, 9)) - BigInt(reserveLamports!);
    if (remaining <= 0n) return null;
    const digits = remaining.toString().padStart(10, '0');
    return `${digits.slice(0, -9)}.${digits.slice(-9)}`.replace(/\.?0+$/, '');
  } catch {
    return null;
  }
}
