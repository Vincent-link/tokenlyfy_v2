# 交易助手新增个人资产页面功能方案

## 一、目标与范围

- **目标**：实现「钱包连接 → 余额同步 → 对话/投研/投资组合」一体化；**同时支持 EVM 与 Solana**，并保留扩展**其他公链**的能力；用**唯一 user_id** 贯通全项目；支持历史会话、推荐问题、个人投资组合与后续上下文/RAG。
- **范围**：**EVM**（Ethereum / BSC / Polygon 等）与 **Solana** 均为正式范围；后端 `wallet/` 已按 `chain_id` 扩展，新增公链时增加 Fetcher 与 RPC 配置即可。用户画像与会话持久化到 SQLite（规划）；前端按**多钱包、多适配层**最佳实践做连接与身份。
- **阶段划分**：
  - **Phase 1（当前）——单链单用户**：profile 中 **`wallet_connections` 仅维护当前钱包所在链的一条记录**（及该链余额快照）；用户切换链后再次 `POST /wallet/link` 时**以当前链覆盖/更新**（不做多链并行聚合）。Agent、投资组合、推荐均按「当前这一条链」理解（该链可为 EVM 或 Solana）。
  - **Phase 2（后续）**：同地址多链、一次 link 多条 `connections`、多链 portfolio 与按链过滤推荐等（见 §2.6）。

---

## 二、唯一 user_id 与登录组件最佳实践

### 2.1 为何按「钱包地址」而非设备/浏览器

- **Web3Modal / Reown AppKit、wagmi（EVM）、Solana Wallet Adapter** 等不提供独立「用户 id」，只提供**钱包地址**（及当前链/集群）；SIWE 等也是用**钱包地址**作为身份。
- 同一钱包在不同设备/浏览器上**地址相同**；同一谷歌账号的嵌入式钱包**地址也固定**。用地址做唯一 id，可做到跨设备、跨浏览器同一用户。
- 因此：**唯一 user_id 由「链类型 + 钱包地址」推导**（见 2.2），不依赖设备或浏览器存储的随机 id。

### 2.2 后端：用地址推导 user_id（最佳实践对齐）

- **规则**：在 `POST /wallet/link` 中，若有有效 `connections`，则用**本次连接的主链 + 主地址**生成稳定 `user_id`，避免 EVM 与 Solana 等不同编码地址在字符串上歧义：
  - **EVM**：`user_id = "addr_evm_" + address.toLowerCase()`（**Phase 1** 下同一地址换 EVM 链如主网↔BSC 仍可约定为同一 `user_id` 或按产品细分；profile 里只保留**当前链**一条 connection）。
  - **Solana**：`user_id = "addr_sol_" + address`（**base58 公钥保持原样**，勿 `toLowerCase()`，以免破坏地址有效性）。
  - **其他公链**：按 `chain_id` 增加前缀或规范化规则（如 `addr_<caip2>_<normalized>`），在实现前写入本文档与《接口设计说明书》。
- **多地址时**：取第一条 `connections[0]`，或按产品约定「主链主地址」。
- **解析顺序**（建议）：
  1. 若 body/header 中带了 `user_id` 且当前请求的 `connections` 与已有 profile 可校验为同一身份，则沿用该 `user_id`；
  2. 否则用本次主链 + 主地址按上式生成 `user_id`，查 profile：若已存在则沿用，否则新建并返回。
- **效果**：同一钱包从哪台设备连接，都得到**稳定、可复现的 user_id**；profile、会话、余额、推荐均按此 id 聚合。

### 2.3 多钱包与默认链（适配层）

不同钱包**默认连接的链不同**，前端**不能**假定全局默认链为某一条，须按钱包类型分别适配：

| 类型 | 典型钱包 | 默认/常见链 | 前端职责 |
|------|----------|-------------|----------|
| EVM | MetaMask、Rabby、OKX（EVM 模式） | 由钱包或用户选中的 `eip155:*` | 使用 **wagmi**（或等价）读取 `chainId`、`address`，映射为 `chain_id` + `address` 再调 `POST /wallet/link`。 |
| Solana | Phantom、Solflare、Backpack | 多为 **Solana 主网/ devnet** | 使用 **@solana/wallet-adapter**（或等价）读取 `publicKey`，`chain_id` 固定为 **`solana`**（与后端 `parse_chain_id` 一致）。 |
| 多链钱包 | 部分钱包同时支持 EVM + Solana | 依用户所选网络 | 以**当前激活网络**为准构造单条 `connection`（Phase 1）；切换网络后再次 link 覆盖 profile。 |

**最佳实践**：连接成功回调内再读取**实际** `chain_id` 与 `address`，**不在** `modal.open()` 上 await；统一封装为 `buildConnectionsFromWallet()`，避免 Phantom 与 MetaMask 混用同一套假定的 `chainId`。

### 2.4 前端：登录组件最佳实践

- **身份**：不自行生成匿名 id 存 localStorage 作为「主 id」；以**后端返回的 user_id** 为准，前端收到后写入 localStorage（如 `tokenlyfy_user_id`）并在后续请求中携带。
- **EVM 会话持久**：Wagmi 配置 **`autoConnect: true`**、固定 storage 前缀；刷新后恢复连接再调 `/wallet/link`。
- **Solana 会话持久**：使用 wallet-adapter 标准 **`autoConnect`** 与固定 storage；连接就绪后同样调 `/wallet/link`。
- **拿地址与链**：EVM 用 **`useAccount()`** / **`useChainId()`**；Solana 用 **`useWallet()`** 的 `publicKey`；二者**不要**混在一个 hook 里假定地址格式相同。

### 2.5 小结表

| 维度 | 做法 |
|------|------|
| 用户唯一 id | 后端由 **链类型 + 地址** 推导（`addr_evm_0x...` / `addr_sol_<base58>` 等） |
| 多钱包 | 按 EVM / Solana **分别适配**；默认链以钱包实际返回为准 |
| 前端 | 持久化并携带后端返回的 `user_id`；autoConnect + 固定 storage |
| 跨设备 | 不依赖设备；同一钱包地址 + 同链类型即得同一 `user_id` |

### 2.6 Phase 1 vs Phase 2（单链 vs 多链）

| 维度 | Phase 1：单链单用户 | Phase 2：多链（后续） |
|------|---------------------|------------------------|
| `wallet_connections` | 仅存 **1 条**（当前 `chain_id` + `address`）；换链后 link **覆盖** | 可存多条，一次同步多链 |
| 余额快照 | 仅当前链 | 按链 key（如 `chain_id:address`）聚合 |
| Agent / 推荐 | 仅当前链上下文 | 可读多链 portfolio，工具里按链选参 |
| 实现成本 | 低，与现有「连接即当前链」一致 | 需前端批量 link、后端 merge 策略 |

---

## 三、用户身份与登录

- **登录**：以「已连接钱包」为准；至少成功调用一次 `POST /wallet/link` 且 profile 中该 user_id 存在 `wallet_connections`。
- **POST /trading/chat**：请求前校验「已登录」——`profile_store.get(user_id)` 存在且 `wallet_connections` 非空；否则返回 401，body 如 `{ "ok": false, "error": "请先连接钱包后再提问" }`。
- **前端**：发送前若未连接钱包（EVM：`useAccount().isConnected === false`；Solana：`useWallet().connected === false`），不发起请求，**弹对话框**「请先连接钱包后再提问」，提供「去连接」打开对应钱包选择（Web3Modal / Solana 适配层）；收到 401 时同样弹窗并引导连接。

---

## 四、数据持久化

### 4.1 用户画像存 SQLite

- 将 **UserProfileStore** 改为 SQLite（如 `memory_data/user_profiles.db`），表含：user_id、coins、timeframe、risk_preference、notes、wallet_connections（JSON）、wallet_balance_snapshot（JSON）、wallet_synced_at。
- 接口保持 get/set/update；`POST /wallet/link` 仍用 `profile_store.update(user_id, ...)` 写入。

### 4.2 历史会话存 SQLite

- **chat_sessions**：session_id、user_id、title、created_at、updated_at，可选 last_message_preview。
- **chat_messages**：id、session_id、role、content、created_at。
- 会话标题：首条 user message 前 N 字，或后续 LLM 生成短标题并更新。

---

## 五、API 设计

### 5.1 现有接口增强

- **POST /wallet/link**  
  - 按 2.2 用 address 推导/绑定 user_id；响应增加结构化 **portfolio**（**Phase 1**：仅当前链；**Phase 2**：可多链）；继续返回 user_id、connections、summary、synced_at。**Phase 1** 写入 profile 时 **`wallet_connections` 建议 replace 为单条当前链**。

- **POST /trading/chat**  
  - 请求体可选 **session_id**；先做「已登录」校验（profile 存在且 wallet_connections 非空），否则 401。  
  - 若有 session_id：从 DB 取该会话 messages，拼当前 message，调 agent，追加 assistant 回复并写回；返回 reply、user_id、session_id。  
  - 若无 session_id：创建新会话并写入首轮，返回新 session_id。

### 5.2 新增接口

- **GET /wallet/portfolio?user_id=**（或 header 传 user_id）：按 user_id 取 wallet_connections，再实时拉链上，返回结构化 portfolio；可选更新 profile 中 snapshot。
- **GET /chat/sessions?user_id=**：分页返回该 user_id 的会话列表。
- **GET /chat/sessions/:session_id?user_id=**：返回该会话及 messages；校验归属。
- **GET /user/context?user_id=**：返回是否已连接、connections、balance_summary，供首页推荐与「识别链/余额」。
- **GET /prompts/recommended**（可选）：返回推荐问题列表及元数据（category、chains、balance_relevant）。

---

## 六、前端页面与交互

### 6.1 首页

- 推荐问题：链上交易相关（个人资产分析、100 美元买什么、热门代币、按链查资产）；进入时若有 user_id 则调 GET /user/context，按是否连接、链、余额档位过滤/排序；点击即发送该问题。
- 未登录不允许提问：发送前若未连接则弹对话框，提供「去连接」；收到 401 同样弹窗。

### 6.2 历史对话页

- 路由如 `/history`；左侧会话列表（GET /chat/sessions），右侧选中会话的消息时间线；底部「继续在此会话中提问」带 session_id 调 POST /trading/chat。

### 6.3 投资组合页

- 路由如 `/portfolio`；GET /wallet/portfolio 展示结构化资产；「同步钱包资产」再次调 POST /wallet/link 或 GET /wallet/portfolio 更新。
- **资产刷新（与正式规格对齐）**：进入资产页时在已连接且具备有效 `user_id` 时 **自动调用一次 `POST /wallet/link`**；链上交易在客户端 **receipt 确认后** 再 **自动调用一次**；去抖、限频与展示 `synced_at` 等约定见 `docs/enterprise/04-接口设计说明书.md` §2.5。

### 6.4 前端持久化与请求

- user_id：仅持久化**后端返回的 user_id**（localStorage）；所有请求携带；响应中若有 user_id 则写回。
- 断开钱包：若产品要求「断开即登出」可清除 localStorage 中 user_id；否则仅断钱包，保留 user_id。

---

## 七、Agent 与上下文

- **交易助手**：每次请求用当前 user_id 取 profile，将 `wallet_summary_only()` 拼入 system prompt；**不在每次提问时调链上**，仅用 profile 中已有快照。**Phase 1** 下快照即当前单链余额。
- **会话**：messages = 该 session 的 history + 本条；无 session 则仅本条。
- **后续**：ContextBuilder 可接入 profile + 历史会话 + MemoryTool + RAG；记忆与 RAG 均按同一 user_id 读写。

---

## 八、推荐问题与「识别链/余额」

- **识别链**：GET /user/context 的 connections（**Phase 1** 为单条当前链；**Phase 2** 为多链列表）。
- **识别余额**：同一接口的 balance_summary；用于「有无/小额/较多」档位，决定是否高亮「100 美元该买哪些资产」「个人资产分析」等。
- **推荐逻辑**：未连接→通用推荐+引导；已连接→按链过滤/排序，按余额档位突出相关推荐。

---

## 九、配置与依赖小结

- **后端 .env**：配置需使用的 **EVM** RPC（`ETHEREUM_RPC_URL`、`BSC_RPC_URL`、`POLYGON_RPC_URL` 等）与 **Solana**（`SOLANA_RPC_URL`）；新增公链时增加对应 RPC 与 Fetcher。
- **前端**：**EVM** 侧 Web3Modal / wagmi，`autoConnect: true`、固定 storage；**Solana** 侧 `@solana/wallet-adapter` 与 Phantom 等，`autoConnect` 一致；请求均带 `user_id`、可选 `session_id`；`POST /wallet/link` 的 `connections` 与钱包实际网络一致（见 §2.3）。
- **余额同步**：仅在 /wallet/link（及可选 GET /wallet/portfolio）调链上并写 profile；用户提问时只读 profile。

---

## 十、实施顺序建议

1. **后端**：UserProfileStore 改为 SQLite；**user_id 由 wallet/link 按 §2.2（EVM / Solana 等）推导**；实现 chat_sessions/chat_messages 及 GET/POST；POST /trading/chat 增加登录校验与 session_id；POST /wallet/link 返回 portfolio；实现 GET /wallet/portfolio、GET /user/context（及可选 GET /prompts/recommended）。
2. **前端**：持久化并携带**后端返回的 user_id**；EVM（Wagmi）与 Solana（wallet-adapter）**分别** autoConnect；发送前未连接弹窗、401 弹窗；首页推荐与 GET /user/context；历史对话页与投资组合页。
3. **联调（Phase 1）**：单链连接与同步；换链后再次 link 覆盖 profile；确认聊天与投资组合均用当前链 profile/portfolio；推荐与当前链/余额一致。
4. **Phase 2（可选后续）**：多链 connections、聚合 portfolio、推荐按多链过滤（见 §2.6）。
