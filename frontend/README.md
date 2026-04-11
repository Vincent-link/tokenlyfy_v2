# Tokenlyfy 交易助手前端

React + Vite + Web3Modal (WalletConnect v2)，多链钱包连接与交易助手对话。

## 环境

- Node 18+
- 后端 API 运行在 `http://127.0.0.1:8000`（或配置 `VITE_API_URL`）

## 配置

复制 `.env.example` 为 `.env` 并填写：

- `VITE_API_URL`：可选，开发时默认用 Vite 代理 `/api` -> `http://127.0.0.1:8000`
- `VITE_WALLETCONNECT_PROJECT_ID`：必填才启用「连接钱包」。到 [WalletConnect Cloud](https://cloud.walletconnect.com/) 创建项目获取 Project ID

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

- **连接钱包**：点击「连接钱包」打开 Web3Modal，支持 Ethereum / BSC / Polygon；连接后自动调用 `POST /wallet/link` 同步到后端
- **user_id**：服务端返回 `addr_evm_*` / `addr_sol_*`，写入 `localStorage`（`tokenlyfy_trading_user_id`），刷新后仍用于 `POST /trading/chat`；**断开钱包**会清除该项与 `tokenlyfy_trading_session_id`
- **交易助手对话**：请求携带 `user_id`（body + `x-user-id`）；**session_id** 存于 `tokenlyfy_trading_session_id`，多轮续聊自动带上；可点「新对话」清空会话并开始新的 `session_id`
- **后端**：用户画像与对话会话落在 SQLite（默认 `memory_data/user_profiles.db`），见根目录 `.env.example` 中 `USER_PROFILE_DB_PATH`
- **推荐问题**：`GET /prompts/recommended`；聊天区展示可点击 chip 填入输入框
- **资产组合**：`GET /wallet/portfolio?user_id=&refresh=1`（前端 `src/api/portfolio.ts`）
