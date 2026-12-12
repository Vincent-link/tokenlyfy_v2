# 链上交易助手开发计划（修订版）

> 历史方案说明：本文记录早期多链设想，不是当前生产安全基线。当前版本采用 Solana 单钱包签名登录、服务端会话身份和 Jupiter V2 状态机；请以 [Solana V1 架构](./solana-v1-architecture.md) 与 [生产就绪说明](./production-readiness.md) 为准。

## 一、目标与范围

- **目标**：新增链上交易助手（B 方案：结构化 tool calling），与现有加密投研助手并存；**前期即支持多链、多钱包**。
- **前端**：**React + Web3Modal (WalletConnect v2)** 等作为连接入口，**EVM（wagmi）与 Solana（Wallet Adapter）分别适配**——不同钱包默认链不同（如 Phantom 偏 Solana、MetaMask 偏 EVM），须在连接就绪后读取实际 `chain_id` 与 `address`；详见 [交易助手个人资产与身份方案](./trading-assistant-portfolio-feature-plan.md) §2.3。
- **后端**：`wallet/` 多链余额、`trading/` 交易助手、API 支持「多连接」的链接与同步。
- **形态**：SaaS 系统；技能体系见 [SaaS 技能体系设计](./saas-skills.md)。
- **与「单链 / 多链」表述的关系（非冲突）**：
  - **工程能力**：`wallet/`、`POST /wallet/link` 的请求体与 `fetch_all_chains` **支持多条 `connections`**，即后端具备多链聚合能力。
  - **产品 Phase 1**（见 [交易助手个人资产与身份方案](./trading-assistant-portfolio-feature-plan.md)）：用户画像中 `wallet_connections` **仅保留当前链一条**，换链再次 link 时**覆盖**；不做多链并行 portfolio。Phase 2 再扩展为同用户多条 connections。
  - 小结：**接口与钱包模块可多链；画像与资产页首期为单链快照策略。**

---

## 二、设计原则与借鉴（OpenClaw）

参考 [OpenClaw](https://openclaw.ai/) 与社区实践，约定如下：

| 原则 | 说明 |
|------|------|
| **AI 辅助，非全自动** | 助手只做查余额、建议、预览交易；签名与上链一律在用户钱包完成，产品文案明确「建议由您确认后自行签名」。 |
| **风控在 Agent 外** | 单笔/单日限额、频率限制在 API 或工具执行层硬编码（配置/环境变量），不交给 LLM 解释；交易类工具执行前做风控校验。 |
| **工具注册表 + Schema** | 统一工具注册表（name → 实现 + JSON schema），执行前校验 arguments；避免未声明工具或参数漂移。 |
| **持久记忆** | 会话态 + UserProfile 长期偏好（常用链、代币、风险偏好），减少重复追问与意图漂移。 |
| **安全** | 不托管私钥；第三方能力若开放则白名单 + 审计，不接未审核插件。 |
| **可观测** | 记录 tool_calls/结果与风控事件（不记私钥），可选 webhook 告警。 |

---

## 三、阶段划分

### 阶段一：基础设施（wallet 多链 + LLM tool_use）

| 序号 | 任务 | 说明 | 产出 |
|------|------|------|------|
| 1.1 | 建 `hello_agents/wallet/` | 包结构、`__init__.py` | 目录与导出 |
| 1.2 | 实现 `balance_types.py` | `ChainId`、`NativeBalance`、`TokenBalance`、`ChainBalance`、`AggregatedBalance` | 统一数据结构 |
| 1.3 | 实现 `fetcher.py` | `ChainBalanceFetcher` 抽象、`fetch(address) -> ChainBalance` | 抽象接口 |
| 1.4 | 实现 `solana_fetcher.py` | Solana RPC：getBalance + getTokenAccountsByOwner | 单链实现 |
| 1.5 | 实现 `evm_fetcher.py` | EVM 通用：eth_getBalance + ERC20，支持 Ethereum/BSC/Polygon | 多链实现 |
| 1.6 | 实现 `registry.py` | `ChainFetcherRegistry`：按 ChainId 取 Fetcher，`fetch_all_chains(connections)` 返回 `AggregatedBalance` | 多链聚合 |
| 1.7 | 配置与文档 | `.env.example` 增加各链 RPC_URL | 配置项 |
| 1.8 | LLM 层支持 tool_use | `core/llm.py` 支持带 `tools` 的请求并解析 `response.tool_calls` | 可发起 tool 请求 |

**里程碑 M1**：wallet 包支持多链查余额；LLM 支持 tools 与 tool_calls。

---

### 阶段二：Tool-Use Agent 基类

| 序号 | 任务 | 说明 | 产出 |
|------|------|------|------|
| 2.1 | 设计 `ToolUseAgent` 接口 | 输入：messages、tools(schema)、max_turns；循环：请求 → 解析 tool_calls → 执行 → 追加 tool_result → 再请求 | 接口约定 |
| 2.2 | 实现 `agents/tool_use_agent.py` | 调用 LLM、解析 tool_calls、按 name 映射执行、支持 cancel_check、max_turns | 可复用 Agent 循环 |
| 2.3 | 工具 schema 与执行映射 | 从工具定义生成 OpenAI/Anthropic 兼容的 tools JSON；执行时按 name 调用对应实现 | schema 生成 + 执行层 |
| 2.4 | 单元测试 | mock tool_calls，验证循环与执行 | 测试通过 |

**里程碑 M2**：通用 tool_use 循环可用。

---

### 阶段三：交易助手核心（trading/）

| 序号 | 任务 | 说明 | 产出 |
|------|------|------|------|
| 3.1 | 建 `hello_agents/trading/` | `__init__.py`、`config.py`（链列表、RPC、确认策略等） | 包与配置 |
| 3.2 | 实现 `prompts.py` | 交易助手 system prompt：多链、仅链上、确认话术、风控提示 | 提示词 |
| 3.3 | 实现 `schemas.py` | 工具 JSON schema（get_balance、preview_tx、request_sign 等） | 工具 schema |
| 3.4 | 实现 `trading/tools/chain_balance.py` | 调用 wallet.registry.fetch_all_chains(connections)，返回多链余额摘要 | 多链余额工具 |
| 3.5 | 实现 `trading/tools/transaction.py` | 按链构建/预览交易，返回待签名 payload 或说明 | 交易构建/预览 |
| 3.6 | 实现 `trading/agent.py` | TradingAgent 组合 ToolUseAgent、prompts、schemas，注册 trading 工具 | 交易助手实例 |
| 3.7 | 实现 `create_trading_assistant` | 工厂函数，返回可调用的交易助手 | 对外入口 |

**里程碑 M3**：交易助手可运行，支持多链余额查询与交易预览。

---

### 阶段四：API 与会话（多连接）

| 序号 | 任务 | 说明 | 产出 |
|------|------|------|------|
| 4.1 | 设计对话 API | `POST /trading/chat`：message、session_id/user_id；返回最终回复或 stream | 接口约定 |
| 4.2 | 实现路由 | 实现 `/trading/chat`，按 session 复用助手 | HTTP 接口 |
| 4.3 | 钱包链接 API（多连接） | `POST /wallet/link` body：`{ "connections": [{ "chain_id", "address" }, ...] }`；同步多链余额，写入 UserProfile | 多链多地址绑定 |
| 4.4 | UserProfile 扩展 | `wallet_connections`、`wallet_balance_snapshot` 按链、`wallet_synced_at`；`to_summary()` 输出多链余额摘要 | 与现有画像兼容 |
| 4.5 | 会话与 user_id | 与 get_anonymous_user_id 或登录 user_id 关联；可选持久化 trading 对话历史 | 会话一致 |

**里程碑 M4**：前端可调 `/wallet/link`、`/trading/chat`，携带多链钱包上下文。

---

### 阶段五：前端（React + 多链多钱包）

| 序号 | 任务 | 说明 | 产出 |
|------|------|------|------|
| 5.1 | 项目初始化 | React（Vite 或 Next.js）、路由、布局、调用 `/trading/chat` 与 `/wallet/link` 的 service | 可运行 SPA |
| 5.2 | Web3Modal | 接入 WalletConnect v2：projectId；配置多链（Ethereum、BSC、Polygon、Solana）；「连接钱包」打开弹窗 | 统一钱包连接 |
| 5.3 | 多连接上报 | 连接/切换链后汇总 connections，调用 `POST /wallet/link` | 多链与后端同步 |
| 5.4 | 交易助手对话页 | 对话 UI、发送消息、展示回复（含 stream）；可选展示已连接链/钱包摘要 | 对话体验 |
| 5.5 | 交易确认与签名（可选） | 助手返回待签名时，前端通过 provider 调钱包 sign，回传或广播 | 闭环交易（可选） |

**里程碑 M5**：用户可在 React 前端通过 Web3Modal 连接多链多钱包并与交易助手对话。

---

### 阶段六：安全、风控与文档

| 序号 | 任务 | 说明 |
|------|------|------|
| 6.1 | 确认与限额 | 交易类 tool 执行前二次确认；单笔/单日限额从 config 或 env 读取 |
| 6.2 | 审计与日志 | 记录 tool_calls 与执行结果（不记录私钥） |
| 6.3 | 文档 | 架构说明、多链多钱包选型、环境变量、Web3Modal projectId |

---

## 四、依赖关系

```
M1 wallet 多链 + LLM tool_use
  → M2 ToolUseAgent
      → M3 trading/ (TradingAgent, tools, prompts, schemas)
          → M4 API + 多连接 /wallet/link + UserProfile 扩展
              → M5 React + Web3Modal 前端
```

---

## 五、前端与钱包选型

| 项目 | 选型 |
|------|------|
| 前端框架 | **React**（Vite 或 Next.js） |
| 钱包连接 | **Web3Modal (WalletConnect v2)**，EVM + Solana，多钱包统一入口 |
| 链与钱包 | **前期即多链多钱包** |
| 登录 | 前期仅「连接钱包」；需要账号体系时再上 SIWE / Sign-in with Solana |

---

## 六、预估工期（人天）

| 阶段 | 内容 | 预估 |
|------|------|------|
| 一 | wallet 多链 + LLM tool_use | 2.5～3 |
| 二 | ToolUseAgent + schema 执行 | 1.5～2 |
| 三 | trading/ 核心 | 2～3 |
| 四 | API + 多连接 link + Profile 扩展 | 1.5～2 |
| 五 | React + Web3Modal + 对话 + 可选签名 | 2.5～3 |
| 六 | 风控、日志、文档 | 0.5～1 |
| **合计** | | **约 10～14 人天** |

---

## 七、验收标准（简要）

- M1：多链（至少 Solana + 1 条 EVM）可查余额；LLM 可返回 tool_calls。
- M2：给定 mock tool_calls，ToolUseAgent 能执行并循环至结束。
- M3：交易助手能对「查我多链余额」等请求正确调用工具并回复。
- M4：`POST /wallet/link` 支持多 connection；`POST /trading/chat` 正常返回。
- M5：React 端通过 Web3Modal 连接多链多钱包，完成与交易助手的对话及多链余额展示。
