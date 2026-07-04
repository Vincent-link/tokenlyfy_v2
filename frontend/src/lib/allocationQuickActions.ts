/** 资产配置类快捷按钮点击后发送的 follow-up 文案（与后端 allocation.py 对齐） */
export const ALLOCATION_QUICK_ACTION_MESSAGES: Record<string, string> = {
  view_allocation:
    '请用表格列出推荐分配比例（含各档位名称与美元金额），并简要说明含义。',
  build_solana:
    '请按当前推荐分配，给出在 Solana 上的具体建仓步骤（先留 gas 与稳定币缓冲，再配置主仓）。若适合单笔示范，可调用 preview_tx 生成一笔 SOL→USDC 或 USDC→目标币的兑换预览。',
  stable_only:
    '请把配置方案改为「只要稳定币（USDC）」，重新给出分配比例、风险说明与操作步骤。',
  more_aggressive:
    '请给出更激进的链上资产配置方案（提高中小盘/主题敞口），用表格列出比例，并明确额外波动与回撤风险。',
  adjust_amount: '我想调整投资金额，请根据我说明的新金额重新给出分配建议。',
};
