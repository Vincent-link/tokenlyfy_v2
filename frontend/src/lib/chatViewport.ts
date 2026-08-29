export interface ScrollMetrics {
  scrollHeight: number;
  scrollTop: number;
  clientHeight: number;
}

/** 用户仍在消息底部附近时，流式回答才自动跟随。 */
export function isNearScrollBottom(
  metrics: ScrollMetrics,
  thresholdPx = 96,
): boolean {
  const remaining = metrics.scrollHeight - metrics.scrollTop - metrics.clientHeight;
  return remaining <= Math.max(0, thresholdPx);
}

/** 聊天首屏使用紧凑的同步时间；完整时间由 title 保留。 */
export function relativeSyncLabel(value: string | null, now = Date.now()): string {
  if (!value) return '尚未同步';
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return value;

  const diff = Math.max(0, now - timestamp);
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 1) return '刚刚同步';
  if (minutes < 60) return `${minutes} 分钟前同步`;

  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前同步`;
  return new Date(timestamp).toLocaleString();
}
