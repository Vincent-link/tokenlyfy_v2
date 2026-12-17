import type { ChatSessionRow } from '../api/sessions';
import { getLocale, type Locale } from '../i18n';

export function sessionDisplayTitle(session: ChatSessionRow, locale: Locale = getLocale()): string {
  const t = (session.title || '').trim();
  if (t) return t.length > 40 ? `${t.slice(0, 39)}…` : t;
  return locale === 'en' ? `Chat ${session.session_id.slice(0, 8)}` : `对话 ${session.session_id.slice(0, 8)}`;
}

function startOfDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

function parseTs(raw: string): number {
  const t = Date.parse(raw);
  return Number.isFinite(t) ? t : 0;
}

export interface SessionTimeGroup {
  label: string;
  items: ChatSessionRow[];
}

/** 按今天 / 昨天 / 近 7 天 / 更早分组 */
export function groupSessionsByTime(
  sessions: ChatSessionRow[],
  locale: Locale = getLocale(),
): SessionTimeGroup[] {
  const now = new Date();
  const today = startOfDay(now);
  const yesterday = today - 86400000;
  const weekAgo = today - 7 * 86400000;

  const labels =
    locale === 'en'
      ? (['Today', 'Yesterday', 'Last 7 Days', 'Earlier'] as const)
      : (['今天', '昨天', '近7天', '更早'] as const);

  const buckets: Record<string, ChatSessionRow[]> = {
    [labels[0]]: [],
    [labels[1]]: [],
    [labels[2]]: [],
    [labels[3]]: [],
  };

  const sorted = [...sessions].sort(
    (a, b) => parseTs(b.updated_at || b.created_at) - parseTs(a.updated_at || a.created_at),
  );

  for (const s of sorted) {
    const ts = startOfDay(new Date(parseTs(s.updated_at || s.created_at)));
    if (ts >= today) buckets[labels[0]].push(s);
    else if (ts >= yesterday) buckets[labels[1]].push(s);
    else if (ts >= weekAgo) buckets[labels[2]].push(s);
    else buckets[labels[3]].push(s);
  }

  return labels
    .filter((label) => buckets[label].length > 0)
    .map((label) => ({ label, items: buckets[label] }));
}
