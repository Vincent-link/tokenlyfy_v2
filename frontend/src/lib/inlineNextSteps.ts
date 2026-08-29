export interface InlineNextStepAction {
  label: string;
  message: string;
  description: string;
}

export interface ParsedInlineNextSteps {
  beforeMarkdown: string;
  afterMarkdown: string;
  heading: string;
  actions: InlineNextStepAction[];
}

export type InlineTradeControl = 'quote' | 'confirm' | null;

export type InlinePortfolioControl = 'show_in_chat' | 'open_page' | null;

/** “查看投资组合”留在对话内；只有明确要求打开页面时才导航。 */
export function classifyInlinePortfolioControl(message: string): InlinePortfolioControl {
  const normalized = (message || '').replace(/\s+/g, '').replace(/[。.!！]+$/u, '');
  if (
    /^(?:请)?(?:打开|进入|跳转到|前往)(?:我的)?(?:投资组合|持仓)(?:页面)?$/u.test(normalized)
  ) {
    return 'open_page';
  }
  if (
    /^(?:请)?(?:查看|看看|显示|查询|分析)(?:一下)?(?:我的|当前)?(?:投资组合|持仓)(?:摘要|概览)?$/u.test(
      normalized,
    )
  ) {
    return 'show_in_chat';
  }
  return null;
}

/** 模型生成的交易控制文案只能定位结构化卡片，不能再次交给模型伪执行。 */
export function classifyInlineTradeControl(message: string): InlineTradeControl {
  const normalized = (message || '').replace(/\s+/g, '').replace(/[。.!！]+$/u, '');
  if (
    /^(?:请)?(?:查看|获取|刷新|重新获取)?(?:一下)?(?:这笔|当前|刚才|上一笔)?(?:交易|兑换)?(?:的)?报价(?:预览)?$/u.test(
      normalized,
    )
  ) {
    return 'quote';
  }
  if (
    /^(?:请)?(?:确认|继续|执行)(?:一下)?(?:这笔|当前|刚才|上一笔)?(?:交易|兑换|订单)?$/u.test(
      normalized,
    )
  ) {
    return 'confirm';
  }
  return null;
}

const LIST_ITEM = /^\s*(?:[-*+]|\d+[.)、])\s+(.+?)\s*$/;

function plainText(value: string): string {
  return value
    .replace(/^#{1,6}\s*/, '')
    .replace(/[\*_`]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function isNextStepHeading(line: string): boolean {
  const normalized = plainText(line)
    .replace(/^[📌✅➡️👉🧭]\s*/u, '')
    .replace(/[：:]$/, '')
    .trim();
  return /^(?:下一步(?:你可以|建议|可选操作)?|接下来(?:你可以|建议|想做什么)?|需要我(?:现在)?(?:再)?帮(?:您|你)?做点别的吗(?:\s*[?？])?(?:比如)?|还需要我(?:帮(?:您|你)?)?做什么(?:\s*[?？])?(?:比如)?)$/u.test(
    normalized,
  );
}

function parseAction(raw: string): InlineNextStepAction | null {
  const cleaned = plainText(raw);
  if (!cleaned || cleaned.length > 220) return null;

  const quoted = cleaned.match(/[「“"]([^」”"]{2,140})[」”"]|`([^`]{2,140})`/u);
  let message = (quoted?.[1] || quoted?.[2] || '').trim();
  let description = '';

  if (quoted) {
    const remainder = cleaned.slice((quoted.index || 0) + quoted[0].length);
    description = remainder.replace(/^\s*(?:→|->|—|–|:|：)\s*/, '').trim();
  } else {
    const pieces = cleaned.split(/\s*(?:→|->|—|–)\s*/u, 2);
    message = pieces[0]
      .replace(/^(?:说|点击|选择|执行|操作)\s*/u, '')
      .replace(/[。；;]$/, '')
      .trim();
    description = (pieces[1] || '').trim();
  }

  if (!message || message.length < 2 || message.length > 140) return null;
  return { label: message, message, description };
}

/**
 * 提取回答中严格位于「下一步…」标题后的列表，保留列表前后的 Markdown。
 * 普通分析列表不会被转换，避免把风险说明误做成操作按钮。
 */
export function parseInlineNextSteps(markdown: string): ParsedInlineNextSteps | null {
  const lines = (markdown || '').replace(/\r\n/g, '\n').split('\n');
  const headingIndex = lines.findIndex(isNextStepHeading);
  if (headingIndex < 0) return null;

  const actions: InlineNextStepAction[] = [];
  let cursor = headingIndex + 1;
  for (; cursor < lines.length; cursor += 1) {
    const line = lines[cursor];
    if (!line.trim()) continue;
    const item = line.match(LIST_ITEM);
    if (!item) break;
    const action = parseAction(item[1]);
    if (action) actions.push(action);
    if (actions.length >= 6) {
      cursor += 1;
      break;
    }
  }
  if (!actions.length) return null;

  return {
    beforeMarkdown: lines.slice(0, headingIndex).join('\n').trimEnd(),
    afterMarkdown: lines.slice(cursor).join('\n').trimStart(),
    heading: '下一步你可以',
    actions,
  };
}
