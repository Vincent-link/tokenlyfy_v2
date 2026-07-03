/** 解析 wallet Balance to_summary() 文本为结构化行，供资产卡片 / 表格展示 */

export interface ParsedAssetRow {
  id: string;
  /** 代币符号或 mint 缩写 */
  label: string;
  /** 兼容旧 UI：副标题或整段余额描述 */
  sub?: string;
  /** 余额列：如 5.258784 JUP */
  balance?: string;
  /** 美元估值（若摘要中含 (~$x.xx)） */
  usd?: number;
  isNative?: boolean;
  raw: string;
}

function stripTrailingUsd(line: string): { text: string; usd?: number } {
  const m = line.match(/\(\~\$([\d,.]+)\)\s*$/);
  if (!m || m.index === undefined) {
    return { text: line.trim() };
  }
  const usd = parseFloat(m[1].replace(/,/g, ''));
  const text = line.slice(0, m.index).trim();
  return { text, usd: Number.isFinite(usd) ? usd : undefined };
}

export function parseChainSummaryText(text: string): { title: string; rows: ParsedAssetRow[] } {
  const lines = text.split('\n').map((l) => l.trim());
  const rows: ParsedAssetRow[] = [];
  let title = '';
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line) continue;
    if (line.startsWith('[')) {
      title = line;
      continue;
    }
    if (line.startsWith('...')) continue;

    const { text: noUsd, usd } = stripTrailingUsd(line);

    const native = noUsd.match(/^原生:\s*([\d.]+)\s+(\S+)$/);
    if (native) {
      const amount = native[1];
      const sym = native[2];
      rows.push({
        id: `native-${i}`,
        label: sym,
        sub: `${amount} ${sym}`,
        balance: `${amount} ${sym}`,
        usd,
        isNative: true,
        raw: line,
      });
      continue;
    }

    const tok = noUsd.match(/^-\s*([\d.]+)\s+(.+)$/);
    if (tok) {
      const amount = tok[1];
      const sym = tok[2].trim();
      rows.push({
        id: `tok-${i}`,
        label: sym,
        sub: `${amount} ${sym}`,
        balance: `${amount} ${sym}`,
        usd,
        isNative: false,
        raw: line,
      });
    }
  }
  return { title, rows };
}

/** 是否为「尘埃」行（有美元价且低于阈值） */
export function isDustRow(row: ParsedAssetRow, thresholdUsd: number): boolean {
  if (row.usd === undefined) return false;
  return row.usd < thresholdUsd;
}

export function sumUsd(rows: ParsedAssetRow[]): number {
  return rows.reduce((s, r) => s + (r.usd !== undefined ? r.usd : 0), 0);
}
