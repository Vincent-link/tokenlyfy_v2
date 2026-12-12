# Noa 当前架构与交易链路

更新日期：2026-11-20。本文描述当前产品运行时；旧通用框架和投研教学模块已归档至 `legacy/helloagents`。

## 部署与职责

Noa 是 React / TypeScript 前端、FastAPI / Python API 和独立后台 worker 组成的模块化单体。API 与 worker 共享 SQLite；生产可使用 Redis 共享限流。数据库表和外部接口沿用现有契约。

```mermaid
flowchart TD
    UI[React 页面与展示组件] --> CTRL[Chat / Portfolio / Swap controllers]
    CTRL --> HTTP[FastAPI routers]
    HTTP --> CHAT[对话 services]
    CHAT --> INTENT[Flash 结构化意图与参数补全]
    INTENT --> AGENT[原生 ToolUseAgent 与只读工具]
    AGENT --> POLICY[证据校验与下一步动作]
    HTTP --> TRADE[SolanaTradingService]
    TRADE --> JUP[Jupiter 报价与订单]
    TRADE --> CHECK[指令校验与 RPC 模拟]
    CHECK --> WALLET[用户钱包确认签名]
    WALLET --> SUBMIT[提交已验证的同一笔交易]
    SUBMIT --> STATUS[持久化状态与链上核对]
    WORKER[后台 worker] --> STATUS
    CHAT --> STORE[TradingStorage 兼容门面]
    STATUS --> STORE
    STORE --> REPO[按领域划分的 repositories]
    REPO --> DB[(SQLite)]
```

`api/app.py` 负责资源创建、配置校验、中间件、生命周期和路由装配。`ApplicationServices` 显式向路由及服务传递资源，业务模块不反向导入应用入口。

`api/services/chat.py` 按顺序协调意图识别、上下文、确定性回复及 Agent；`chat_shortcuts.py` 处理记忆、已审阅事实、持仓卡、价格提醒和兑换控制，`agent_chat.py` 负责工具事件、证据政策、回复和动作落库。

`TradingStorage` 保留原方法作为兼容门面。SQL 分入 profiles、sessions、recommendations、ledger、memory、alerts、metadata 七类 repository；`SQLiteDatabase.connect()` 统一提供提交、回滚和连接关闭。交易意图表由 `solana_trading` 自己维护，通过连接协议使用同一数据库。

前端 controller 管理网络请求、取消、钱包身份和状态；展示组件渲染对应区域。兑换继续使用 `swapDraftReducer`，没有引入第二套交易状态机。样式按区域拆分并保留原来的加载顺序。

## 对话到兑换

1. 钱包签名登录后，服务端将用户会话绑定到钱包。模型输入中的地址不能替换已绑定身份。
2. 意图模型识别操作及缺失参数。币种使用已选资产或钱包持仓的可信 mint；数量缺失时继续澄清，全部或百分比数量使用实时余额确定。
3. 报价服务检查金额、代币信息、风险规则和路由。回答层只能基于已核验结果解释，推荐动作只能选择允许的候选。
4. 准备交易时校验交易指令、账户、资产流向、最低到账、权限变化及费用边界，再做 RPC 模拟。未知或不支持的路由不会放行。
5. 用户在当前钱包确认签名。服务端比对准备时的消息内容，保存签名对应的交易意图，然后提交同一笔已签名交易。
6. 浏览器与 worker 查询该签名的链上状态，并核验实际资产变化。恢复查询不创建新交易；允许重发时也仅重发保存的相同字节。
7. 结果持久化后更新交易状态卡、活动与钱包信息。确认前阻止重复提交；终态不会被迟到的供应商响应覆盖。

## 风控与模拟的边界

| 层次 | 作用 |
| --- | --- |
| 资产与报价风险 | 权限、集中度、流动性、价格影响及金额限制等确定性检查 |
| 交易内容校验 | 校验服务端准备的指令与用户意图一致，限制不支持的指令和资产流向 |
| RPC 模拟 | 提交前试运行交易，检测执行错误及预期余额变化；不是实盘成交，也不是收益回测 |
| 签名与状态绑定 | 防止更换钱包、替换消息、重复提交及用错误签名覆盖原交易 |
| 回答证据政策 | 区分工具事实、估算、未知成本和未确认成交，避免模型虚构交易结果 |

本次精简没有改变风险阈值、路由允许范围、成本计算公式或模型配置。它也没有增加虚拟资金的模拟交易账户。

## 交易状态与开关

- `submitted`：已有签名，等待链上确认。
- `unknown`：提交结果不确定、供应商失败或恢复重试已用完；仍保留原签名继续核对，不能据此宣布失败或重新下单。
- `confirmed`：链上确认且交易语义核验通过。
- `failed`：原签名对应的链上执行明确报错。
- `expired`：按有效期和链上查询规则证实未落链后过期。

`SOLANA_TRADING_ENABLED` 与 `SOLANA_SUBMIT_ENABLED` 关闭时禁止新提交及恢复重发。`SOLANA_RECONCILE_ENABLED=1` 仍允许只读核对；关闭它才停止核对任务。`SOLANA_PREPARE_ENABLED`、`SOLANA_TRADE_PIPELINE_V2` 继续按现有规则控制准备流程。生产环境缺失必要开关时拒绝开放对应能力。

## 保留与归档

运行时保留模型封装、原生 Agent 引擎、工具注册、钱包适配、Solana 交易、SQLite、价格提醒和 Noa 评测所需的轻量追踪。EVM 余额适配仍作为只读能力保留；产品交易仍以 Solana 为范围。

RAG、通用记忆框架、协议集成、训练、其他 Agent 范式、通用评测和旧示例保留在归档中。Noa 的实际长期记忆服务、FTS 索引及 `evals/noa` 未归档。归档目录不在生产导入链或安装包内。

当独立扩容或独立发布成为实际需要时，再考虑沿现有领域边界拆服务；当前继续共享部署和数据契约。
