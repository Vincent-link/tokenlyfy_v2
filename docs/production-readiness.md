# Noa 生产上线与恢复手册

更新日期：2026-12-12

本手册说明当前可发布边界、生产配置、发布步骤、验证与回滚。完整风险分析和分阶段实施计划见 [MVP 上线判定与实施方案](mvp-go-live-plan.md)，许可证洁净室替换记录见 [许可证合规审计](license-compliance-audit.md)。本文不构成投资、财务、税务或法律意见。

## 当前发布结论

- **可发布**：单机或 PostgreSQL+Redis 多副本受控 Beta；独立交易语义校验器（`SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE = True`）已完成并在提交前强制执行。
- **公开发布前置**：仍需显式完成许可证书面签字/独立干净仓导出（`PRODUCTION_LICENSE_APPROVED=1`）、凭证轮换、专用 RPC/Jupiter 配额、外部告警、备份恢复演练及极小额主网验收。
- **代码强制门禁**：`SOLANA_TRADING_ENABLED` / `SOLANA_PREPARE_ENABLED` / `SOLANA_SUBMIT_ENABLED` / `SOLANA_RECONCILE_ENABLED` 默认全部失败关闭；所有交易提交必须通过独立交易语义校验与 RPC 原样模拟。

## 已落地的运行边界

### 身份与会话

- 钱包 challenge 绑定地址、origin 和有效期，数据库原子消费，不能并发重放。
- 启动会清理旧版明文 session token；运行时只接受摘要 token，历史明文凭据不会继续生效。
- 浏览器仅使用 `HttpOnly` Cookie；生产拒绝 Bearer 暴露、HTTP/通配 origin、开发签名旁路和非 Secure Cookie。
- API 使用 `TrustedHostMiddleware` 精确校验 `Host`；生产拒绝缺失、通配、带协议/端口或仅 loopback 的 `TRUSTED_HOSTS`。Nginx 对未知 HTTP/HTTPS Host 直接关闭连接，并只向 API 转发已配置的 `server_name`。
- 登录钱包 A 后扩展切换到 B，会话立即失效，所有写操作要求 B 重新签名登录。
- 闲置会话默认 60 分钟失效，后台轮询不会伪造用户活动延长会话。
- Nginx 覆盖客户端转发头；API 仅信任配置的代理网段，并按用户和真实客户端 IP 共享限流。

### 对话与上游降级

- 请求体默认最多 16 KiB、消息最多 8 KiB；流队列有界。
- 端到端截止时间默认 90 秒，心跳不超过 8 秒；前端另有首事件、静默与总时限。
- 同一会话只允许一个进行中的 turn；未知内部错误和供应商原始响应不会返回浏览器。
- Jupiter/RPC 超时、限流、无路由和服务错误使用稳定错误码，不会把上游 401/403 误当成用户退出。

### 钱包、活动与资产

- 未安装、未解锁、无返回地址、拒绝、弹窗阻止和签名超时均有可恢复状态。
- 最近活动按链上签名幂等持久化、合并、倒序展示；RPC 故障时使用标记过期的缓存，不伪装为空记录。
- 钱包强制刷新、活动同步/历史回填和动态推荐分别限流；使用认证用户与可信客户端 IP 双桶，缓存读取和本地分页不消耗上游预算，限流器故障时失败关闭。
- 投资组合明确标注数据时间、同步范围、未知成本和外部转入；盈亏不是完整税务报告。
- 原生 SOL 质押仓位可读；解除质押/提取写操作默认关闭。

### 交易状态与熔断

交易意图状态为：

`awaiting_signature → submitting → submitted/unknown → confirmed/failed`

- 交易卡为可编辑草稿；改数量会让旧报价与已准备交易立即失效。
- 输入资产不足和 SOL 网络费不足是两个结构化错误，不给出误导性的调整建议。
- 服务端验证已签名字节与已准备订单绑定；只有链上 `confirmed/finalized` 才生成成功记录。
- worker 不持有私钥、不重建交易；未知提交仅能在上限内重发完全相同的已签名字节。
- 终态、过期和重试耗尽记录会立即清除已签名交易及钱包签名；可恢复中间态仅按提交恢复窗口短期保留。
- API/worker 每轮重新读取总开关和阶段开关；所有 Compose 默认值均为 `0`。

### 容器与数据

- API/worker 固定非 root UID，根文件系统只读，丢弃 Linux capabilities，并限制内存、CPU、PID 和日志轮转。
- Redis 只保存短期限流窗口，无持久化，不能作为业务事实来源。
- SQLite 使用 WAL 和 online backup，数据目录自动收紧为 `0700`，DB/WAL/SHM 收紧为 `0600`，并拒绝符号链接替换；它仍只适用于单写主机 Beta，多主机或水平扩容前必须迁移 PostgreSQL。
- 价格提醒默认关闭；启用时必须提供匹配的 VAPID 密钥，Push endpoint 会做协议、域名、密钥和数量校验。

## 生产环境最低配置

下面配置只允许启动**受控只读 Beta**：

```dotenv
APP_ENV=production
APP_ORIGIN=https://noa.example.com
APP_DOMAIN=noa.example.com
LETSENCRYPT_EMAIL=ops@example.com
# 正常服务监听宿主机 80/443；首张证书签发前不要先启动 frontend。
APP_PORT=80
APP_HTTP_PORT=80
APP_HTTPS_PORT=443

WALLET_AUTH_ALLOWED_ORIGINS=https://noa.example.com
TRADING_CORS_ORIGINS=https://noa.example.com
# 必须是精确主机名，不含协议、端口或通配符；后两项仅供容器内 API 健康检查。
TRUSTED_HOSTS=noa.example.com,localhost,127.0.0.1
WALLET_AUTH_COOKIE_SECURE=1
WALLET_AUTH_EXPOSE_BEARER_TOKEN=0
RATE_LIMIT_REDIS_URL=redis://redis:6379/0
TRUSTED_PROXY_CIDRS=172.16.0.0/12

LLM_BASE_URL=https://your-llm-provider.example/v1
LLM_API_KEY=replace-me-in-secret-manager
SOLANA_RPC_URL=https://your-dedicated-solana-rpc.example/rpc
JUPITER_API_KEY=replace-me-in-secret-manager
SOLANA_MAX_ORDER_USD=20
SOLANA_MAX_PRICE_IMPACT_PCT=1

SOLANA_TRADING_ENABLED=0
SOLANA_TRADE_PIPELINE_V2=0
SOLANA_PREPARE_ENABLED=0
SOLANA_SUBMIT_ENABLED=0
SOLANA_RECONCILE_ENABLED=0
PRICE_ALERT_MONITOR_ENABLED=0
PRODUCTION_LICENSE_APPROVED=0
```

密钥应由宿主机 secret manager 或权限为 `0600` 的部署环境文件注入，不要写进镜像、Compose、前端变量或 Git。

## 首次 HTTPS 部署

前提：域名 A/AAAA 记录已指向服务器，云防火墙和主机防火墙已开放 80/443，80 端口未被其他进程占用。

1. 展开并检查配置：

```bash
docker compose --env-file .env.production \
  -f compose.yaml -f compose.https.yaml config --quiet
```

2. 在启动 Nginx 前签发首张证书：

```bash
docker compose --env-file .env.production \
  -f compose.yaml -f compose.https.yaml \
  --profile tls-bootstrap run --rm --service-ports certbot-bootstrap
```

3. 启动正常服务。`.env.production` 中的 `APP_PORT=80` 让 HTTP 仅用于 ACME challenge 和 HTTPS 跳转。可先复制 `.env.production.example` 为 `.env.production`（权限 `0600`）并替换占位密钥：

```bash
# 单机 SQLite Beta：
docker compose --env-file .env.production \
  -f compose.yaml -f compose.https.yaml up -d --build

# 推荐生产栈（PostgreSQL + 自动 Alembic 迁移 + 多 Worker + HTTPS）：
docker compose --env-file .env.production \
  -f compose.yaml -f compose.postgres.yaml -f compose.https.yaml up -d --build
```

4. 验证：

```bash
curl --fail --proto '=https' --tlsv1.2 https://noa.example.com/healthz
curl --fail --proto '=https' --tlsv1.2 https://noa.example.com/api/health/live
curl --fail --proto '=https' --tlsv1.2 https://noa.example.com/api/health/ready
# 未知 Host 必须被拒绝，不能返回 SPA、跳转或 API 内容（预期为空响应/连接关闭）。
curl --insecure --resolve attacker.invalid:443:127.0.0.1 \
  --max-time 5 --output /dev/null --write-out '%{http_code}\n' \
  https://attacker.invalid/ || true
```

常驻 `certbot` 服务每 12 小时检查续期，Nginx 每 6 小时重载证书。不要用裸 IP HTTP 作为 Phantom/Backpack 的生产入口。

## 发布前预检与验证

后端：

```bash
python -m pip install 'uv==0.10.12'
uv sync --frozen --extra trading-api --group dev
uv lock --check
uv run --frozen python -m pytest -q
uv run --frozen python -m pip_audit --local
uv run --frozen python -m compileall -q hello_agents scripts
```

前端：

```bash
cd frontend
nvm use
npm ci --legacy-peer-deps
npm test
npm audit --audit-level=high
npm audit --omit=dev --audit-level=high
npm run build
cd ..
```

生产配置门禁：

```bash
uv run --frozen python scripts/preflight_production.py \
  --env-file .env.production --profile controlled-beta
```

预检和 Compose 必须使用同一个 `.env.production`；不要预检一个文件、再让 Compose 隐式读取另一个 `.env`。当前 shell 中的同名环境变量优先于 env 文件，发布前也要检查 CI/宿主机没有遗留覆盖值。

`public-trading` 目前必须失败并指出“交易提交暂不可用：独立交易指令语义校验尚未完成”。在验证器真正落地前，不得改常量或测试来绕过门禁。

还需在 Docker 守护进程可用的发布机执行镜像构建与启动冒烟测试；仅 `docker compose config` 通过不代表容器可运行。

### 供应链发布门禁

- 当前 Compose/Dockerfile 中仍有基于标签的基础镜像引用，标签可变，不能仅凭仓库测试证明发布当天拉取的镜像内容不变。
- 发布流水线必须先由运维/安全人员解析并审批 Redis、Nginx、Certbot、Python、Node 基础镜像的真实 registry digest，再使用 `name:tag@sha256:...` 固定；不得在代码评审中猜测或盲填未知 digest。
- 对最终 API/前端镜像生成 SBOM，执行漏洞扫描与签名/来源验证，并把 digest、扫描结果和构建日志保存为发布证据。高危漏洞或 digest 漂移必须阻断发布。

## 备份与恢复

每日执行 online backup，并把产物同步到加密异机存储。Compose 的业务数据库位于 `tokenlyfy_data` 命名卷，不是宿主机仓库下的 `memory_data`。先一次性创建仅容器 UID `10001` 可写的备份目录：

```bash
sudo install -d -m 0700 -o 10001 -g 10001 /srv/noa/backups
```

然后从与当前发布版本一致的 checkout 只读挂载维护脚本，并让一次性 API 容器直接备份命名卷：

```bash
docker compose --env-file .env.production \
  -f compose.yaml -f compose.https.yaml run --rm --no-deps \
  -v "$PWD/scripts:/app/scripts:ro" \
  -v /srv/noa/backups:/backups \
  api python /app/scripts/backup_sqlite.py backup \
  --source /app/memory_data --output /backups --keep 14

docker compose --env-file .env.production \
  -f compose.yaml -f compose.https.yaml run --rm --no-deps \
  -v "$PWD/scripts:/app/scripts:ro" \
  -v /srv/noa/backups:/backups \
  api python /app/scripts/backup_sqlite.py verify \
  /backups/noa-sqlite-YYYYMMDDTHHMMSSZ
```

上面的目录仍在本机，任务成功后还必须把完整备份目录（数据库与 `manifest.json`）同步到加密异机存储，并在异机再次执行校验。直接在源码 checkout 执行 `--source memory_data` 只适用于非 Compose 的本地运行，不能替代上述生产备份。

每月至少一次在隔离目录恢复并验证 `integrity_check`。恢复流程：停止唯一写主机、保存故障现场副本、验证备份 SHA-256、恢复到新目录、运行只读检查，再切换数据卷。不要直接覆盖仍在运行的数据库。

## 灰度顺序

1. 只读 Beta：交易与质押写开关全关，验证登录、账户切换、余额、活动、发现、对话、提醒和退出。
2. 报价/准备：只有交易语义验证完成后，白名单开启总开关与准备阶段，提交仍关闭，观察至少 48 小时。
3. 极小额提交：Phantom/Backpack 分别验证 SOL→稳定币、稳定币→SOL、SPL→SPL，以及拒签、超时、失败和刷新恢复。
4. 任一未知程序、异常资产变化、重复提交、未收敛 `unknown` 或错误率超阈值，立即关闭总开关。

## 回滚

- 交易异常：`SOLANA_TRADING_ENABLED=0`，重启 API/worker，确认 worker 不再恢复提交。
- 上游异常：关闭对应阶段，保留带时间戳的只读缓存和明确降级提示。
- 版本异常：回滚到上一个不可变镜像；不要盲目回滚数据库文件。
- 数据损坏：停止写入，保留现场，从已验证备份恢复到隔离目录后再切换。
- 凭证泄露：先在供应商侧撤销/轮换，再替换部署 secret 并重启；删除本地文件不能使旧凭证失效。

## 上线所有者仍需签字确认

- 所有曾出现在聊天、截图、日志或 Git 历史中的密码、API key、VAPID key 和 session 已撤销并轮换。
- 完整备份后用 `git filter-repo` 清理历史生成物/敏感文件（包括曾被跟踪的 `memory_data/session_id` 与 `memory_data/gradio_chat_sessions.json`），作废相关会话并让全员重新 clone；不得在协作中无通知强推历史。
- CC BY-NC-SA 4.0 的商业使用已获得书面授权，或运行时已迁移到许可兼容实现。
- 正式域名、证书续期、专用 RPC/Jupiter 配额、外部监控告警、隐私与数据保留政策已验收。
- 双钱包小额主网矩阵、熔断演练和备份恢复演练均有记录。

上述任一项未完成，都只能保持受控 Beta，不能标记为公开真实资金 MVP。
