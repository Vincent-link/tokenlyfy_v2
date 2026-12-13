# Noa — Full-Stack Solana AI Trading Assistant & Long-Tail Execution Guard

> **English Overview** | [中文文档](#noa--solana-链上交易助手)
> *Data powered by CoinGecko API.*

**Noa** is a production-oriented, full-stack Solana AI trading assistant built with **Python 3.12 / FastAPI** and **React / TypeScript (Vite)**. Users inspect portfolios, analyze PnL & attribution, audit long-tail execution quality before trading, validate swap routes, and track on-chain execution—while **all transaction signing remains strictly non-custodial in the user's wallet**.

> *Architecture note: Built on a slimmed runtime base (`hello-agents`, retaining upstream attribution and license), with the Noa Solana trading engine, deterministic semantic transaction validator, CoinGecko Long-Tail Execution Guard, React/TypeScript swap state machine, reconciliation worker, and offline evaluation harness independently architected and implemented.*

## Built for the Long Tail Hackathon (Dec 2026)

Added cleanly on branch `feat/coingecko-longtail-execution-guard` (clearly separated from pre-existing Noa modules):

- `hello_agents/coingecko/` — TTL-cached async CoinGecko Onchain Solana client (`client.py`), typed contracts (`models.py`), and pure deterministic pre-trade auditor (`execution_audit.py`).
- `hello_agents/solana_trading/risk.py` (`assess_long_tail_execution_risk`) — Deterministic risk-policy bridge that cannot be weakened or bypassed by LLM prose.
- `hello_agents/trading/tools/coingecko_market.py` — Read-only `audit_solana_execution_quality` Agent tool.
- `hello_agents/api/routers/execution_audit.py` — Wallet-optional read-only HTTP routes (`GET /solana/execution-audit` & `GET /solana/execution-audit/presets`) with rate limiting and optional Jupiter cross-check.
- `frontend/src/pages/ExecutionGuardPage.tsx` & `frontend/src/components/ExecutionAuditCard.tsx` — Interactive `/execution-guard` UI featuring 4 one-click scenarios (including a deterministic thin-pool `BLOCK` replay), 24h OHLCV sparkline, pool-depth comparison, and holder security telemetry.
- `tests/coingecko/test_execution_audit.py` & `frontend/tests/executionAuditPresenter.test.mjs` — Offline deterministic unit & HTTP integration tests.

### Screenshots

| 1. Hard Pre-Trade Gate (`BLOCK` Stress Replay) | 2. Live CoinGecko Audit (`2 SOL → BONK`) |
| :---: | :---: |
| ![Noa Thin-Pool BLOCK Gate](docs/screenshots/01-thin-pool-block.png) | ![Noa Live BONK Audit](docs/screenshots/02-live-bonk-pass.png) |

**3. 24h OHLCV Volatility, Security Telemetry & Top 5 Solana Liquidity Pools (`Data powered by CoinGecko API`)**

![Noa Solana Pools and CoinGecko Attribution](docs/screenshots/03-live-bonk-pools-attribution.png)

## How CoinGecko API is Used

Noa uses **CoinGecko Onchain Solana API** (`pro-api.coingecko.com/api/v3/onchain` when `COINGECKO_API_KEY` is configured, with automatic zero-config fallback to CoinGecko's official GeckoTerminal Onchain API `api.geckoterminal.com/api/v2` sharing the identical JSON:API schema) across four endpoints before any wallet signs:

1. `GET /networks/solana/tokens/{mint}` — Live USD reference price, FDV, total reserve depth, and 24h volume.
2. `GET /networks/solana/tokens/{mint}/pools` — Top Solana DEX pools (Raydium, Orca, Meteora, PumpSwap), primary reserve USD, pool creation age (`pool_created_at`), and 24h buy/sell order-flow counts & unique traders.
3. `GET /networks/solana/pools/{pool_address}/ohlcv/hour?aggregate=1&limit=24` — 24h hourly candles used to deterministically compute **24h realized volatility**, **peak-to-trough max drawdown**, **24h VWAP**, and a volatility-and-depth-adjusted **recommended slippage cap (bps)**.
4. `GET /networks/solana/tokens/{mint}/info` — Holder count, top-10 holder concentration, mint/freeze authority status, developer holdings, GT Score, and honeypot telemetry.

Every Jupiter swap quote is cross-checked against CoinGecko reference pricing (`quote_vs_coingecko_deviation_bps`) and top-pool depth (`order_to_top_pool_pct`). Hard deterministic gates emit `pass`, `caution`, or `block` (e.g., blocking orders exceeding 5% of pool depth, ultra-thin pools `< $15,000`, adverse quote deviations `>= 400 bps`, or honeypot flags).

*Attribution: Data powered by CoinGecko API.*

## How Solana is Used

- **Jupiter Swap V2 + Deterministic Pre-Sign Validation (`hello_agents/solana_trading/`)**: Independently parses unsigned `shared_accounts_route_v2` / `route_v2` transactions (SPL, native SOL, restricted Token-2022, idempotent ATA), enforces Compute Budget fee caps (`<= 100,000 lamports`), runs Solana RPC simulation on both preview and prepare stages, and retries with bounded `excludeDexes` when an unsupported DEX instruction appears.
- **Non-Custodial Wallet Flow & Reconciliation**: Wallet signing happens strictly in the user's Solana wallet (`@solana/wallet-adapter-react`); a dedicated background worker (`hello_agents.api.worker`) reconciles submitted signatures against canonical finalized Solana state.
- **Zero-Wallet Read-Only Demo Mode**: Visit `/execution-guard` after starting the API and frontend to test live Solana long-tail mints or the deterministic thin-pool stress replay with no wallet connection or funds required.

## Quick Verification

```sh
uv sync --frozen --extra trading-api --group dev
test -f .env || cp .env.example .env
uv run --frozen --extra trading-api python -m pytest -q tests/coingecko/
npm --prefix frontend ci --legacy-peer-deps
npm --prefix frontend test && npm --prefix frontend run build
```

### One-Click Cloud Demo Deployment (Render / Railway)

A self-contained single-container image (`deploy/hackathon.Dockerfile`) builds the React/TypeScript SPA (`VITE_DEFAULT_ROUTE=execution-guard`) and serves it directly from FastAPI with all trading write switches fail-closed (`SOLANA_TRADING_ENABLED=0`, `SOLANA_SUBMIT_ENABLED=0`):

- **Render**: Connect this repo via **New Blueprint Instance** using `render.yaml` (free tier supported; optional `COINGECKO_API_KEY` env var).
- **Railway**: Connect this repo directly (`railway.json` automatically builds `deploy/hackathon.Dockerfile` and checks `/health/live`).

---

# Noa · Solana 链上交易助手

Noa 通过对话帮助用户查看钱包、分析持仓、发现资产、核对兑换报价和跟踪交易结果。前端使用 React / TypeScript，后端使用 FastAPI / Python；交易由用户选择的钱包确认并签名。

当前代码采用模块化单体。`hello_agents` 导入名与 `hello-agents` 包名继续保留，以兼容启动命令和现有集成。旧的通用 Agent、RAG、训练及教学示例已归档至 [legacy/helloagents](legacy/helloagents/README.md)，不进入产品安装包。

## 本地运行

使用 Python 3.12、uv 和 Node 22.20+（前端版本见 `frontend/.nvmrc`）。

```sh
uv sync --frozen --extra trading-api --group dev
# 已有 .env 时保留原配置；新环境从模板开始。
test -f .env || cp .env.example .env
```

在 `.env` 中配置主回答模型 `LLM_*`、意图模型 `INTENT_LLM_*`、Solana RPC 与 Jupiter 服务。完整字段说明见 [.env.example](.env.example)。模型凭证仅放在后端环境中，不能写入 `VITE_*`。

启动 API：

```sh
uv run --frozen --extra trading-api uvicorn hello_agents.api.app:create_app --factory --host 127.0.0.1 --port 8000
```

另开终端启动后台 worker，用于核对已提交交易和价格提醒：

```sh
uv run --frozen --extra trading-api python -m hello_agents.api.worker
```

另开终端启动前端：

```sh
cd frontend
nvm use
npm ci --legacy-peer-deps
npm run dev
```

访问 `http://localhost:5173`。Vite 将 `/api` 代理到本机 `8000` 端口，保持登录 Cookie 同源。开发环境的 `/docs` 提供接口说明；`/health/live` 检查进程，`/health/ready` 检查数据库和启动时的模型连接探测。

配置模板默认关闭交易。报价、准备、提交与结果核对分别有开关；实际可执行范围仍取决于交易内容校验和 RPC 模拟。停止新提交时可关闭 `SOLANA_TRADING_ENABLED` / `SOLANA_SUBMIT_ENABLED`，同时保留 `SOLANA_RECONCILE_ENABLED=1` 继续核对已有交易。

## 代码导航

| 目录 | 职责 |
| --- | --- |
| `frontend/src/components` | 对话、持仓、报价和交易状态的展示 |
| `frontend/src/hooks` | 对话、持仓和兑换的请求与交互控制 |
| `frontend/src/lib/swapDraftState.ts` | 兑换草稿状态机 |
| `hello_agents/api/app.py` | 服务装配、middleware、生命周期和路由注册 |
| `hello_agents/api/routers` | 登录、对话、持仓、交易状态等 HTTP 入口 |
| `hello_agents/api/services` | 对话编排、钱包快照和事实回复 |
| `hello_agents/api/chat_ui` | 对话动作、资产身份、历史卡片与输出契约 |
| `hello_agents/trading`、`agents` | 意图、模型路由、原生工具循环与回答政策 |
| `hello_agents/solana_trading` | Jupiter、风险检查、指令校验、模拟、提交和确认 |
| `hello_agents/infrastructure` | SQLite 连接、schema 和按领域分组的 repositories |
| `hello_agents/models`、`observability` | 用户画像与可选执行追踪 |
| `tests`、`evals/noa` | 产品回归与离线回答评测 |
| `legacy/helloagents` | 通用框架和旧教程存档，不被产品导入 |

## 数据位置

默认 SQLite 文件为项目内 `memory_data/user_profiles.db`，可用 `USER_PROFILE_DB_PATH` 显式设置。聊天、画像、长期记忆、成本补录、活动账本、提醒和交易意图沿用现有 schema；本次拆分不需要搬迁业务数据。旧 JSON 画像仅在迁移逻辑启用时导入。

生产安装应显式指定可写的数据路径并持久化该目录。备份工具见 [scripts/backup_sqlite.py](scripts/backup_sqlite.py)。浏览器仍保存界面偏好和兑换恢复信息；登录凭证由 HttpOnly Cookie 管理。

## 验证与维护

```sh
uv run --frozen --extra trading-api python -m pytest -q
npm --prefix frontend test
npm --prefix frontend run build
uv build
```

CI 还会安装只含生产依赖的 wheel，离线检查 API、SQLite 持久化、原生 Agent 和只读 worker，防止本地残留依赖掩盖打包问题。普通回归不使用真实钱包签名或真实交易。

- [当前架构与交易链路](docs/solana-v1-architecture.md)
- [精简改造范围及验收结果](docs/noa-code-slimming.md)
- [交易内容校验器](docs/solana-swap-validation.md)
- [持仓成本与归因](docs/noa-portfolio-attribution.md)
- [发布检查](docs/solana-v1-release-checklist.md)
- [生产部署](docs/production-readiness.md)

保留原项目作者归属与 [LICENSE](LICENSE)。旧框架说明见 [归档 README](legacy/helloagents/FRAMEWORK_README.md)。
