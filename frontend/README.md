# Tokenlyfy 交易助手前端

React + Vite + Phantom（Solana Wallet Adapter），链上交易助手对话与资产组合。

## 环境

- Node 18+
- 浏览器安装 [Phantom](https://phantom.app/) 扩展
- 后端 API 运行在 `http://127.0.0.1:8000`（或配置 `VITE_API_URL`）

## 配置

复制 `.env.example` 为 `.env` 并填写：

- `VITE_API_URL`：可选，开发时默认用 Vite 代理 `/api` -> `http://127.0.0.1:8000`
- `VITE_SOLANA_RPC_URL`：可选，Solana RPC（默认 mainnet-beta 公共节点）
- `VITE_REFERRAL_CODE`：可选，顶栏推荐码展示

## 安装与运行

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 http://localhost:5173

## 功能

- **登录方式**：仅 Phantom 钱包；点击「连接 Phantom」授权后即可使用
- **user_id**：服务端根据公钥生成 `addr_sol_<base58>`，写入 `localStorage`；断开钱包会清除 `user_id` 与会话
- **资产同步**：连接后自动 `POST /wallet/link`，后端通过 Solana RPC 拉取 SOL / SPL 余额并写入用户画像
- **交易助手**：`POST /trading/chat` 携带 `user_id` 与可选 `session_id`
- **投资组合**：`GET /wallet/portfolio?user_id=&refresh=1`
