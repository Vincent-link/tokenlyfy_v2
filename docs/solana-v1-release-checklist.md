# Solana V1 发布清单

## 2026-08-30 本地与主网验收结论

当前结论：**功能质量已达到受控内测 / 小范围 Beta 标准，但尚未达到公开商业主网发布标准。**

已验证：

- 后端自动化测试、前端 8 组脚本用例、TypeScript 与 Vite production build 已纳入 CI；运行时统一为 Node 22.20.0。
- 原生回答流式输出已用 3,157 字长输入验证，页面收到多个连续增长的增量片段；多轮追问与跨会话长期记忆可用。
- 会话刷新后可自动恢复；隐式偏好不会在确认前声称“已保存”；“上线不少于 30 天”可结构化保存。
- Jupiter 候选资产、详情与实时报价可用；SOL 报价入口已修正为 `USDC → SOL`，非交易白名单资产不再展示误导性报价入口。
- RPC 全失败时保留最后一次成功的投资组合快照；21 个代币的滚动列表和“查看全部 / 收起”交互已在浏览器验证。
- 实时 `0.01 SOL → USDC` 报价、滑点切换与钱包未连接安全门已验证。
- 最近一笔由本项目执行的主网交易，服务端状态为 `confirmed`，链上为 `finalized`、无错误，活动识别为 `Swap / Success`（`2 USDT → 0.02605889 SOL`）。验收没有额外发起新交易。
- React Router 已升级到 7.18.3；CI 会审计实际 Web 生产依赖。Solana adapter 自动拉取但不会进入 Web 产物的 React Native/Metro peer 工具仍受上游 `image-size` 公告影响，因此被明确排除在 Web runtime audit 之外并持续跟踪。

公开商业发布前仍阻塞：HelloAgents 当前为 `CC-BY-NC-SA-4.0`，商业化必须取得授权或迁移运行时；正式域名 HTTPS / Secure Cookie、生产告警与配额、托管数据库、双向小额主网矩阵和故障演练尚未全部验收。

## P0：允许真实资金前必须完成

- [ ] 取得 HelloAgents 商业授权，或完成许可兼容的运行时迁移。
- [ ] 配置正式 HTTPS `APP_ORIGIN`、`WALLET_AUTH_COOKIE_SECURE=1`，并验证 Phantom 与 Backpack SIWS。
- [ ] 配置专用 Solana RPC 与 Jupiter API key，设置配额、超时和告警。
- [ ] 用小额主网资产完成 SOL→USDC、USDC→SOL、失败、过期和重复执行测试。
- [ ] 演练 `SOLANA_TRADING_ENABLED=0` 熔断，确认报价、建单与执行全部停止。
- [ ] 根据业务风险确认 `SOLANA_MAX_ORDER_USD` 和 `SOLANA_MAX_PRICE_IMPACT_PCT`。
- [ ] 产品若要收取自有交易费，按 Jupiter Swap V2 Referral 配置并做费率披露验收；当前版本仅展示 Jupiter 报价中的实际总费率。
- [ ] 备份交易意图与会话数据库；公开测试前迁移到托管 PostgreSQL 或验证 SQLite 单实例约束。
- [ ] 增加错误率、Jupiter 延迟、RPC 延迟、订单失败率和登录失败率告警。

## P1：内测版质量门

- [x] CI 后端测试、Python 依赖审计、前端全量测试、构建和 Web production dependency high audit 已配置。
- [x] 资产发现只展示通过最低风险门槛的候选，并明确“非收益承诺”。
- [x] 每次确认页显示输入/输出资产、最低到账、价格影响、风险项和当前钱包。
- [x] 断开或切换钱包后旧会话不能继续创建/执行订单。
- [x] 同一 `requestId` 只能成功消费一次；过期订单要求重新报价。
- [x] 客服可使用全局交易开关暂停报价、建单和执行，且不需要重新发布前端。

## 本地验收

```bash
python -m pip install -e ".[trading-api]" pytest
python -m pytest -q

cd frontend
npm ci --legacy-peer-deps
npm test
npm audit --audit-level=high
npm audit --omit=dev --audit-level=high
npm run build
```

同源联调：后端运行在 `127.0.0.1:8000`，前端使用 `VITE_API_URL=/api` 并由 Vite 代理。容器验收可运行 `docker compose up --build` 后访问 `http://localhost:8080`。
