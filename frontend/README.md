# Tokenlyfy 交易助手前端

React + Vite + Solana Wallet Standard，提供资产发现、交易预览、钱包签名和交易助手对话。

## 环境

- Node 20.19.4+
- 后端 API 运行在 `http://127.0.0.1:8000`（或配置 `VITE_API_URL`）

## 配置

复制 `.env.example` 为 `.env` 并填写：

- `VITE_API_URL`：本地保持 `/api`，由 Vite 代理到后端，避免跨站 Cookie 问题
- `VITE_SOLANA_RPC_URL`：生产请使用带配额与监控的专用 Solana RPC

## 安装与运行

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 http://localhost:5173

## 构建

```bash
npm run build
npm run preview  # 预览 dist
```

## 功能

- **连接钱包**：通过 Wallet Standard 发现 Phantom、Backpack 等 Solana 钱包，用 SIWS 消息证明钱包所有权
- **登录会话**：服务端签发 HttpOnly Cookie；`user_id` 只作为界面状态，服务端不会信任客户端传入的身份
- **资产发现**：使用 Jupiter Tokens V2 数据和确定性风险规则筛选候选资产
- **交易执行**：服务端生成绑定当前钱包的 Jupiter V2 订单，钱包展示并签名，服务端只执行已登记且未过期的单次交易意图
- **交易助手对话**：`session_id` 支持多轮上下文；交易必须经过显式预览和钱包确认
- **分层记忆**：动态 Token 窗口、会话滚动摘要、钱包隔离的长期偏好/观点和服务端交易事件；支持对话内确认、撤销、查看与忘记
- **后端**：用户画像、对话、摘要与长期记忆落在 SQLite（默认 `memory_data/user_profiles.db`），见根目录 `.env.example` 中 `USER_PROFILE_DB_PATH`
- **推荐问题**：`GET /prompts/recommended`；聊天区展示可点击 chip 填入输入框
- **资产组合**：`GET /wallet/portfolio?user_id=&refresh=1`（前端 `src/api/portfolio.ts`）
