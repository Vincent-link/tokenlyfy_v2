# 价格提醒与站内通知方案

## 目标

让已登录用户用自然语言创建价格策略，例如“CATE 跌到 $0.005 时提醒我”。系统只监控和通知，不自动交易、不请求钱包签名。

首版范围：

- Solana SPL Token，按 mint 唯一识别资产。
- 美元价格阈值，支持“跌到或低于”和“涨到或高于”。
- 一次性策略，默认 30 天有效。
- 连续两次价格采样满足条件后触发，降低瞬时异常价格造成的误报。
- 站内通知、未读角标、单条/全部已读，以及策略的查看、暂停、恢复、取消。
- 浏览器 Push 是可选增强；即使用户未授权 Push，站内通知仍完整可用。

暂不包含：自动买卖、百分比涨跌、止盈止损组合、重复提醒、邮件/短信、EVM 资产。

## 用户流程

1. 用户在聊天中输入资产、方向和目标价格。
2. 服务端从钱包资产快照/上下文解析 symbol 对应的 Solana mint，返回结构化确认卡。
3. 用户点击“启用提醒”，服务端校验身份、mint、阈值和 Jupiter 实时价格后保存策略。
4. 后台监控器按配置周期批量读取价格；连续命中后以数据库事务将策略置为 `triggered`，同时写入一条站内通知。
5. 前端右上角通知中心每 30 秒刷新未读状态；用户也可在“价格提醒”页管理全部策略。

## 架构与数据

```text
聊天规则解析 -> POST /alerts -> price_alerts
                                  |
                            定时批量采样
                                  |
                         Jupiter Price API V3
                                  |
                         原子判断 / 去重触发
                                  |
                         alert_notifications
                                  |
                  顶部通知中心 + 价格提醒管理页
```

`price_alerts` 保存用户、mint、方向、阈值、状态、最近价格、连续命中数和有效期。状态流转为：

```text
active <-> paused
active  -> triggered
active/paused -> expired
active/paused -> cancelled
```

`triggered`、`expired`、`cancelled` 是终态，不能重新激活。`alert_notifications` 保存通知正文、业务 payload、创建时间和已读时间。通知 ID 使用 `{alert_id}:triggered`，配合事务和唯一主键保证同一策略只通知一次。

## API

- `GET /alerts`：列出当前用户的全部策略。
- `POST /alerts`：创建策略；相同的暂停策略会恢复，进行中/暂停策略上限为 50。
- `PATCH /alerts/{id}`：暂停或恢复。
- `DELETE /alerts/{id}`：取消。
- `GET /alerts/notifications`：列出站内通知，可只取未读。
- `POST /alerts/notifications/{id}/read`：单条已读。
- `POST /alerts/notifications/read-all`：全部已读。
- `/alerts/push/*`：可选 Web Push 配置和订阅。

所有接口使用现有钱包签名会话鉴权，并按 `user_id` 隔离读写。

## 价格源与可靠性

价格来自 [Jupiter Price API V3](https://developers.jup.ag/docs/price)。官方接口单次最多查询 50 个 mint；监控器会去重并分批请求。Jupiter 可能因流动性或价格可靠性不足而省略某些资产，这种情况不会错误触发，后续采样会继续重试。

监控器已拆到 Compose 的独立 `worker` 服务；API 进程默认不启动监控循环。生产环境只应运行一个该 worker 实例。数据库事务用于避免重复通知，但 SQLite 仍是单主机方案；扩展为多个 worker 或多个主机前，应迁移到托管数据库并增加分布式租约或任务队列。

## 后续演进

1. 将行情采样和 API 服务拆分，增加失败率、采样延迟、触发数和通知积压监控。
2. 抽象通用 `notifications` 表和投递渠道，接入 Web Push、邮件、Telegram 等用户偏好。
3. 支持重复策略、冷却时间、百分比变化、持仓盈亏和组合条件。
4. 当规模超过单机 SQLite 时迁移 PostgreSQL，并用行情订阅/共享价格缓存降低外部请求量。
