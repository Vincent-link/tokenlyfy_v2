# 百炼 Flash 推荐动作选择器

## 职责与边界

普通 Agent 回答结束后，单独调用百炼 `qwen3.8-flash` 从有效候选中选择 1–3 个下一步动作；没有有效候选时返回空列表。
意图、参数和后续话题的语义理解使用 `qwen3.8-flash` 的结构化结果；服务端负责资产绑定、数值校验、风险决策限制和卡片控件。钱包签名、报价、余额预检继续使用现有执行流程。

聊天入口先调用 Flash，输出严格 JSON：意图、咨询/操作模式、兑换数量与资产、草稿控制、价格提醒条件、充值需求和后续主题。线上不再用正则从用户句子提取这些字段；解析失败或模型停用时只继续非操作回答，不凭关键词创建草稿。`chat_semantics.py` 绑定可信 mint、校验精确数量、读取已保存草稿；同名资产必须有明确身份，`__ALL__` 只读取当前钱包快照。知识问题由 Flash 分类后可从已审核事实库直接回答。

前端保留动作 `id` 与 `kind`，分别处理 `message`、`navigate`、`deposit`、`trade_control`；报价/确认控件使用 `control` 字段。前端只验证字段类型和长度，不从文案推断操作，也不从 Markdown 表格或编号列表提取按钮。确认控件只定位 Review，签名仍需钱包确认。

新消息保存 `semantic_schema_version` 与 `actions_schema_version`；历史加载不会再用旧文本解析器重建其交易草稿或替换其推荐动作。

选择器不是自由生成交易指令的模型。服务端先用已验证的资产身份、钱包快照和当前风险决策构建候选动作，Flash 只能返回候选 ID，不能修改币名、mint、金额或提示文字。有效候选已通过参数、重复与风险限制检查；Flash 返回空列表时保留首个候选，不以增加交易次数或承诺收益为目标。

## 一次请求如何工作

1. 接收语义模型的 `semantic_context`，包含 `follow_up_topics`、`focus_symbols`、`focus_mints`、`suppress_follow_ups`、`request_mode` 和 `allow_deposit_guidance`。停止后续建议、待处理交易等限制由结构化字段表达，不从正文关键词判断。
2. 将焦点绑定到钱包快照、本轮可信工具或会话内已有的资产身份；同名代币有多个 mint 时不猜合约，核心币符号必须对应官方 mint。历史身份不携带旧交易决策。
3. 优先遵守本轮可信风险决策，再处理精确交易草稿与资产发现结果；其他场景按语义话题构建只读模板池。盈亏话题一次提供核对依据、成本资料清单、计算口径，由 Flash 根据回答选择，不用正文正则判断成本是否缺失。
4. 用动作 ID 和显式 `assets` 字段删除近期已展示的同资产、同操作动作，校验 mint、精确金额、字段类型和长度。导航入口可重复保留。
5. Flash 根据本轮问题、最终回答、近期对话和候选动作选择、排序；严格校验返回 ID，不接受模型添加新文案或未知动作。
6. Flash 返回空列表且仍有有效候选时，回退到首个候选并记录 `empty_selection`；候选为空时保持空列表并记录 `no_candidates`。将结果及来源保存到消息元数据，前端按同一份结构化数据展示，不从正文重建动作。

历史继承只用于保持对话主题，不证明旧余额、旧价格、风险结论仍然有效。
`follow_up_asset_refs` 与本轮 `asset_refs` 分开存储，前者不进入交易或风险决策授权。
金额来自钱包快照的动作明确要求重新核验，不能据此直接签名。

生产调用向 `plan_contextual_follow_up_actions` 传入 `semantic_context`，走独立的结构化候选构建器，不执行旧的 `_goal_candidates`、`_pnl_cost_candidates`、正文关键词匹配或 `build_safe_follow_up_actions` 自然语言推断。未传入该字段的旧调用暂保留离线兼容路径。

`follow_up_topics` 只接受 `balance`、`pnl`、`concentration`、`liquidity`、`authority`、`fees`、`transfer_fee`、`delegate`、`discovery`、`general`。普通 `message` 动作只发送文本；报价卡片操作使用 `kind: trade_control` 和 `control: quote`，且仅在 `request_mode: action`、精确交易草稿有效时生成。确认交易仍由已有交易审核流程处理。

## 配置

```dotenv
TRADING_INTENT_LLM=1
INTENT_LLM_MODEL_ID=qwen3.8-flash
FOLLOW_UP_LLM_ENABLED=1
FOLLOW_UP_LLM_MODEL_ID=qwen3.8-flash
FOLLOW_UP_LLM_TIMEOUT_SECONDS=4
```

默认使用百炼兼容接口。主模型的 `LLM_BASE_URL` 为百炼官方地址时，默认沿用同一地域；否则使用中国内地地址。
可以用 `FOLLOW_UP_LLM_BASE_URL` 显式配置接口。

密钥优先级：

1. 独立的 `FOLLOW_UP_LLM_API_KEY`。
2. 百炼官方域名下的 `DASHSCOPE_API_KEY`。
3. 目标域名与主模型百炼官方域名完全一致时，复用 `LLM_API_KEY`。

不会将其他模型供应商的主密钥发送给百炼。自定义代理必须配套显式独立密钥。
密钥仅放入部署环境或忽略提交的本地 `.env`，不写进代码、前端或测试夹具。

接口使用 `response_format: {"type": "json_object"}` 与 `enable_thinking: false`，参见[百炼结构化输出文档](https://help.aliyun.com/zh/model-studio/qwen-structured-output)。

## 超时、错误和停用

独立总超时默认 4 秒，配置范围为 0.25–10 秒；关闭 SDK 自动重试。
主回答先输出，再等待动作选择。超时、限流、配置缺失或返回值无效时，直接使用已通过同一套精确参数与重复过滤的安全候选，不丢失主回答。
模型空选择只回退一个有效候选，仍遵守纯知识回答、待处理交易、止损等原有动作限制，不补入已被过滤的动作。
用户停止请求时传播取消，不继续后台选择动作。

设置 `FOLLOW_UP_LLM_ENABLED=0` 可停用模型选择，保留安全候选回退；不需要改变主模型配置。

消息元数据记录：

- `actions_source`：`bailian_flash` 或 `deterministic_fallback`。
- `actions_model`：实际提供最终选择的模型；使用确定性回退时为 `null`。
- `actions_reason`：`selected`、`empty_selection`、`timeout`、`invalid_response`、`upstream_error`、`not_configured`、`disabled` 或 `no_candidates`。
- `quick_actions`：最终用于展示及点击的完整动作。
- `follow_up_asset_refs`：仅用于续接本会话的资产身份与来源。

只发送有长度限制的对话摘录与候选文本，不序列化整个用户画像、认证元数据或原始工具输出。
发送前屏蔽可识别的 API key/Bearer token；错误日志仅记录异常类型，不记录请求正文或密钥。

## 验证范围

自动测试覆盖：

- 历史 PUMP 风险讨论不跳转到钱包中价值更高的 JUP；同名多 mint 不猜测。
- 继承的历史身份不携带旧价格、旧余额、旧推荐决策。
- 精确金额、mint 与动作文本不可被选择模型篡改。
- 同资产同动作跨轮去重；无有效候选时保持 0 条，有效候选下模型空选择保留 1 条，不强行补齐 3 条。
- 盈亏话题同时提供依据、资料、口径候选；按结构化动作 ID 和资产字段去重，不从回答正文判断成本状态。
- 生产路径禁用旧自然语言启发式入口后仍可生成、选择动作；话题覆盖全部语义枚举。
- 交易报价使用明确卡片控件；咨询模式、无效数量、核心币 mint 不匹配、禁止后续建议及本轮不交易决策都不会生成报价控件。
- 错误 JSON、未知 ID、超长/截断输出、超时、取消、供应商错误和缺失配置。
- 百炼地域配置、主密钥复用限制、日志与提示隐私保护。
- 普通与流式聊天接口、数据库持久化、历史重新加载均返回一致的动作及来源；覆盖 SOL 成本资料不足且模型空选择的回归场景。
- 前端展示全部有效动作、保留精确点击消息、不从正文补回已拒绝的交易建议。

普通测试默认关闭真实选择器；专用测试使用模拟接口，避免误消耗本地密钥额度。
2026-09-22 曾使用旧版 `qwen3.7-flash` 与合成 PUMP 上下文验证真实百炼接口，两轮分别约 1.36 秒和 1.27 秒，返回“解释 PUMP 持仓集中度口径”和“核验 PUMP 流动性数据”。这不代表 `qwen3.8-flash` 的连通性验证，也不代表全面回答质量或收益评测，未执行钱包交易。

```bash
.venv/bin/python -m pytest -q
cd frontend
npm test
npm run build
```

前端测试需使用项目要求的 Node.js 22.20.0 或以上版本。

2026-09-25 使用合成消息验证 `qwen3.8-flash` 真实接口：明确兑换指令返回 ExactIn 参数，引用相同指令并明确只咨询费用时返回 consultation 且不带交易参数；成本缺失场景选择了“查看 SOL 成本资料清单”和“解释 SOL 盈亏计算口径”。测试未创建订单或请求签名。模型 ID 及结构化输出支持参见[官方模型说明](https://help.aliyun.com/zh/model-studio/qwen3-8-flash)。
