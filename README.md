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
