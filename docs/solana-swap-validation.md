# Solana 兑换交易校验

当前实现放行经过完整检查的 Metis `shared_accounts_route_v2` 和单池 `route_v2`、v0、ExactIn 交易。
支持经典 SPL、原生 SOL 输入/输出、受限 Token-2022 输入/输出和幂等 ATA 创建，包括 PUMP ↔ SOL。
非共享账户的多跳/拆分路线、gasless、referral、任意账户创建/转账及其他路由仍拒绝；可以展示参考报价。
支持某币种不等于它的所有路线均能执行，每次都以实际指令、账户和模拟结果为准。
`SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE` 表示校验器已实现，不代表任意交易可提交。
生产环境的五个交易开关默认仍为 0。

## 报价阶段的路线检查

已连接钱包且提交能力开放时，`/swap/preview` 会向 Jupiter 传入该钱包的 `taker`，
用与准备阶段相同的独立校验器检查并模拟未签名交易。只有检查通过才返回
`submission.enabled=true`。此过程不保存交易意图，也不向浏览器返回交易字节、
request ID 或可复用的签名审核凭据。未提供钱包的只读调用只能返回参考报价。
检查通过时可返回只含金额的 `costs`，分别展示网络费、账户租金、预计退回的租金和额外解包的已有 WSOL。

当允许的 DEX 标签下返回未知指令版本或不支持的附加账户 slice 时，校验器给出
仅用于内部排除路线的 DEX 标签。预览和准备会自动把该标签加入本次请求的
`excludeDexes`，最多尝试三次（含初次报价），每次重新校验金额、费用、完整交易和 RPC 模拟。
只排除失败步骤对应的标签，保留其他池；排除项不写入全局缓存，也不影响其他钱包或币对。
上游忽略排除项、无替代路线或次数耗尽时停止；余额、费用、指令内容异常和模拟失败不触发该重试。
429、网络错误及取消信号继续由既有错误和端到端超时机制处理。准备只保存最终通过审核的
报价、交易字节及对应凭据；预览始终不写入意图。提交和恢复不会调用此重选流程。

仍无兼容路线时保留报价，返回禁用的 `submission` 和白名单内的 `route_reason`，
区分原生 SOL、账户处理、路线指令及 DEX 类型等限制。前端提前禁用准备按钮，
展示具体原因；固定能力限制提示更新参考报价，路线变化才有机会解决的情况提示
重新检查路线。账户缺失不再统一建议充值 SOL。日志仅记录稳定错误码、原因枚举及
校验器的函数/行号；重选日志只增加尝试次数和本地白名单内的 DEX 标签，
不记录交易字节、钱包地址、提供商原文或配置密钥。

有钱包的报价请求使用 `priorityFeeLamports=94999`、`broadcastFeeType=maxCap`，
为单签名基础费 5,000 lamports 和舍入保留空间；不请求 Jito tip。上游参数只用于
提前约束构建，校验器仍从 Compute Budget 指令独立计算费用，超过 100,000 lamports
返回 `NETWORK_FEE_LIMIT_EXCEEDED`，前端明确提示费用超限，不混作余额不足或格式错误。

DEX 筛选不能保证生成的交易指令一定受支持，且预览与准备之间路线可能变化。
`/swap/prepare` 仍须重新获取并校验完整交易；预览成功不能授权后续不同的消息。
所有请求仍受现有端到端超时约束，检查失败或超时均不开放签名。

2026-11-20 未签名实测：0.001 SOL → USDC 的初始路线返回 `BisonFi` 标签、
二进制枚举 205，现有解析器未支持该版本。自动排除后分别选到 Meteora DLMM 和 Whirlpool，
两次正常报价均在约 3.8 秒内通过完整账户校验与 RPC 模拟，没有签名、广播或新增真实交易记录。
此改动没有直接放行枚举 205；新增指令版本仍需按协议依据补齐解析与对抗测试后才能支持。

追加回归（2026-11-20）：新增 30 个用例，覆盖替代路线的数量/最低到账/滑点/mint/钱包篡改、
模拟失败、第三次重选成功时的最终凭据绑定、多跳/拆分路线的失败步骤定位、非空附加账户、
429/无路线、审核中取消、钱包暂停及并发钱包隔离。相关测试 478 项通过，全量 2658 项通过、2 项跳过。
实时报价与未签名模拟覆盖 0.0001/0.001 SOL → USDC（0.5%/1% 滑点）、0.001 SOL → PUMP、
1 PUMP → SOL、1 JUP → USDC，共 6 个成功模拟场景；另验证 1 SOL 请求在余额不足时于报价前拦截。
连续请求中 3 次遇到 Jupiter 429，按 10 秒间隔降频复测后均符合预期；这些限流不能记作首次模拟成功。
测试全程未签名、未广播，真实交易意图数量保持 27 条。未覆盖真实钱包签名、广播和最终成交。

## 信任边界

- `solders` 解析完整消息，限制单一钱包签名人、钱包手续费支付者和消息大小。
- 通过配置的 Solana RPC 解析地址表，验证表 owner、激活范围、停用状态、索引及重复账户。
- 独立解析 Jupiter 指令的输入数量、报价输出、滑点和平台费；冻结服务端请求中的币种、
  钱包和数量，并绑定解析出的收款账户、Jupiter PDA、实际 Token 程序、路由图及池账户。
- 顶层接受 Compute Budget、单次已支持的 Jupiter 指令，以及下文严格限定的账户处理指令。当前 DEX 枚举为
  Whirlpool (17)、Whirlpool SwapV2 (47)、Meteora DLMM (38)、Meteora DLMM SwapV2 (75)、
  Meteora DAMM v2 (108)、BisonFi V2 (141)、BisonFi MarketBacked (177)。
  47/75 的 `RemainingAccountsInfo` 仅接受无附加账户的形式；未知或非空 slice 拒绝。
  接口的 DEX 标签仅用于请求筛选，不作为程序白名单。未知程序、未知可写账户、
  其他钱包资产账户和带授权的 Token 账户拒绝。
- 原封不动模拟待签名消息，不替换 blockhash。检查 RPC 的实际输入扣款、最低输出、
  钱包 SOL 费用、其他账户 lamport 变化、内部 SPL 转账以及模拟后的账户权限。
  只允许已核算的兑换、WSOL 处理、网络费和账户租金。最大网络费为 100,000 lamports，
  最大平台费为 10 bps，不支持额外小费。
- Token-2022 可作为输入、输出或路线内部资产；钱包账户仅限本笔的付款和收款账户。mint 必须在
  已解析路线中、以只读方式提供，且只含元数据扩展或 program ID 为空的 TransferHook。
  转账费、启用的 hook、永久代理及未知扩展均拒绝。账户只接受 ImmutableOwner 和
  非 transferring 状态的 TransferHookAccount，同时保留无 delegate/close authority 限制。
  CPI 只允许已核验账户间、mint 一致的 `TransferChecked`；模拟前后额外比较这些账户
  除余额字段外的完整数据、owner 和租金。确认阶段重新核对同一组中间账户与 CPI。
- Whirlpool SwapV2 / Meteora DLMM SwapV2 所需的固定 Memo 程序仅作为只读辅助账户允许；内部 memo 不得带
  账户参数，文本限 256 字节。顶层 memo、可写 Memo 程序和未知程序仍拒绝。
- 单池 `route_v2` 单独解析账户布局，禁止替代收款账户，只接受已核验池/PDA 的输入、
  输出金库。CPI 仅允许钱包输入 → 输入金库、输出金库 → 钱包，以及声明的输入/输出费用。
  输入费用计入精确输入数量，不能额外扣款；输出费用只能从本笔新收到的资产中扣除，
  不能动用原有输出余额。费用基数与 feeMint 绑定，上限为已审核费率；扣费后净到账仍须
  满足最低到账，并与钱包及费用账户的余额变化一致。其权限和租金同样在模拟后复核。
- 审核摘要及消息哈希单独保存到 `solana_trade_intents.validation_json`，有效期 45 秒。
  前端在准备阶段核对消息哈希，展示收款钱包和模拟网络费；用户第二次点击才打开钱包。
  签名前同步校验消息未变，保持浏览器点击触发钱包的行为。
- 提交和恢复都检查冻结的审核记录，再核对钱包签名及完整消息。旧订单缺少审核记录时
  不可重新广播。数据库的原子状态转换继续阻止同一个订单重复提交。
- 确认时通过 RPC `getTransaction` 复核消息、地址表及实际余额变化。结果不符时将钱包
  记录到 `solana_trade_wallet_halts`，后续准备、提交和恢复停止；须核查原因后由运维处理。
  RPC 尚未返回交易详情时保持待核对，不能仅凭确认状态标记成功。

程序 ID 和受信任 RPC 是信任根；模拟不能保证成交价格或第三方链上程序没有漏洞。
支持范围之外的变更需要补齐解析、账户约束、模拟与对抗测试后才能放行。

## SOL、ATA 和凭据版本

`metis-accounts-v2` 位于 `extended_validation.py`、`account_lifecycle.py` 和 `transaction_effects.py`。
已有 `metis-spl-v1` 订单保留原版确认校验。新订单涉及 SOL、Token-2022 或 ATA 时执行完整 v2 检查，
不会忽略旧检查的失败。未知凭据版本拒绝。

- SOL 输入：只接受当前钱包向本笔 WSOL 付款账户存入精确输入 lamports，然后 `SyncNative`。
  顺序、数量、接收账户必须匹配；禁止其他顶层 System 转账。
- SOL 输出：独立核对实际 WSOL 兑换所得与最少到账，再验证关闭 WSOL 账户且退款只到当前钱包。
  租金和账户内原有 WSOL 均不计入本次兑换输出；若同时解包已有 WSOL，审核卡单独告知。
- ATA：仅接受 `CreateIdempotent`，通过钱包、mint、Token 程序独立推导地址。付款人和账户持有人
  都必须是当前钱包。新建时核对内部的账户大小查询、System 创建、ImmutableOwner 初始化和 token 初始化；
  账户已存在时要求幂等调用不产生额外效果。拒绝任意 System create、createWithSeed 等未覆盖方式。
- 租金：按验证过的账户大小向 RPC 获取免租金额；只允许本笔所需的账户。交易前 SOL 必须覆盖
  输入金额、网络费以及全部新账户租金，不能拿交易结束后才退回的租金抵扣。前端“预留费用后最大”
  使用已检查路线的费用估算，改变金额会令原审核失效，准备阶段重新核算。
- Token-2022：仅支持元数据、ImmutableOwner、禁用的 TransferHook 及非执行状态的 TransferHookAccount。
  转账税、活动 hook、永久代理和未知扩展继续关闭；PUMP 的当前扩展组合纳入测试。
- 同时核对模拟 token 行、原始账户快照、lamport 余额和 CPI；不能凭模拟成功码单独放行。
  AMM 可携带未初始化的可选 PDA，但其模拟后必须仍为空、SOL 变化为零、不得通过 CPI 初始化。
  WSOL 池账户可有未同步的捐赠余额，该额外余额必须保持不变。
- 共享路线的费用账户可能与共享输入或输出账户相同，产生自身转账。仅允许已声明费用账户上
  一次符合币种和授权约束的自身转账，其金额必须与最终实际留存费用一致，仍受费率上限约束；
  不将其计为实际资金移动，也不允许其他账户、重复次数或金额不符的自身转账。
- `shared_accounts_route_v2` 的 `event_authority` 按链上 IDL（`C88XWfp26heEmDkmfSzeXP7Fd7GQJ2j9dDTUsyiZbUTa`）
  仅接受标准 `__event_authority` PDA，或在 `authority_id < 16` 时接受与该指令一致的 `program_authority` PDA（节省交易账户位）；
  `authority_id >= 16` 或任意第三方地址仍拒绝。经典 SPL 币对涉及共享路线平台费、输入侧费用或未初始化的可选 AMM PDA 时，
  交由 `metis-accounts-v2` 从头执行完整校验。

2026-11-07 回归覆盖 SOL 双向、已有/新建 ATA、Token-2022、直达/共享路线、地址表、
解析/二进制 CPI、费用和退款替换、额外转账、账户权限修改、余额不足、模拟失败、凭据过期和旧订单兼容。

## 提交后的确认与过期

执行接口超时或 502 只表示提交结果未知，不能直接作为成功或失败的依据。
`/execute` 按 [Jupiter V2 接口定义](https://developers.jup.ag/docs/api-reference/swap/execute)
把 `lastValidBlockHeight` 序列化为字符串，本地保存与过期比较仍使用整数。
提交异常日志保留 request ID、execute/recover 阶段、上游 HTTP 状态、稳定错误码、
异常类型和耗时；不记录原始错误正文、请求头或已签名交易。
Noa 的 502 也可能来自上游 400/401/403 等错误，不能仅据访问日志断定 Jupiter 返回了 502。
查询始终绑定原 request ID 和签名，使用 `getSignatureStatuses(searchTransactionHistory=true)`。
签名不存在时，核对原消息的 blockhash 已在 finalized 链上失效，且 finalized 区块高度
超过订单的 `lastValidBlockHeight`；随后再次查询签名历史，要求响应 context slot 不早于
过期检查的 slot。再次查询仍无记录才转为 `expired / transaction_expired`，展示“未成交”。
期间若查到成功或失败，按链上结果处理；RPC 超时、缺字段、落后或格式异常均保留待核实。
终态不能被旧的 pending 回调覆盖，并清除可重放的签名材料。

聊天状态卡在提交后和恢复会话时自动核对；串行查询按 3、10、30 秒退避，网络错误继续重试，
离开会话或得到终态即停止。初次执行恢复最多等待 15 秒，之后由状态卡继续反馈。
相同状态不重复写入聊天与记忆；旧历史里同一 request ID 的多条状态只显示最后一张卡。
查询不会重新构建、签名或广播交易。过期未成交后，用户可重新报价并自行确认新的交易。
本地真实钱包验证仅获取报价、准备未签名消息和 RPC 模拟，测试意图写入隔离的临时数据库。
当前钱包确认和真正上链仍由用户执行；模拟并非虚拟资金的模拟交易账户。
本次实测 PUMP → SOL 与 SOL → PUMP 均通过报价校验和准备阶段，返回 `metis-accounts-v2`
凭据并进入 `awaiting_signature`。前端已验证到唤起钱包签名之前，未签名、未广播。

## 协议依据与验证

Jupiter 指令布局取自链上 IDL 账户
`C88XWfp26heEmDkmfSzeXP7Fd7GQJ2j9dDTUsyiZbUTa`，其 owner 为
`JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4`。
IDL 只在开发核对时读取，运行时不会从远端自动更新校验规则。

2026-10-25 核对：`BisonFiMarketBacked` 为 `Swap` 枚举第 177 项，仅有
`a_to_b: bool` 字段。该版本和 141 都使用 `BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi`，
Jupiter API 均标记为 `BisonFi`，因此按 DEX 名称筛选不会排除未识别的指令版本。
MET → USDC 实测路线经过 Meteora DLMM 与 BisonFi MarketBacked；补齐 177 解析后，
相同未签名交易通过既有账户校验与 RPC 模拟。新增合成回归覆盖两个方向、地址表、
非法布尔值、截断或额外字节、池 owner、收款人、钱包资产、金额、费用及模拟结果。
审核凭据结构与所有资金约束未变，现有凭据版本保持兼容；未知枚举仍拒绝。

2026-10-25 后续核对：MET → USDC 的拆分路线还可能经过 PUMP 的 Token-2022 池，
并使用 `MeteoraDlmmSwapV2` (75) 与 `WhirlpoolSwapV2` (47)。前者携带
`RemainingAccountsInfo { slices: Vec<RemainingAccountsSlice> }`，后者在方向布尔值后
携带其 Option。即便使用普通 SPL 币对，Whirlpool SwapV2 仍要求只读 Memo 程序。
新增覆盖这些布局、split 路由、Token-2022 扩展及实际内部转账的校验，避免按 DEX
标签通过筛选后，在账户阶段出现笼统的校验失败。审核凭据新增中间账户和辅助程序
字段，并纳入既有摘要哈希；读取旧凭据时默认空集合，旧普通 SPL 交易仍可核对。

随后复现到单池直达的 `route_v2`，以及网络费 107,713 lamports 超过原有上限的
共享账户路线。补齐单池布局与输出费用流向校验，并在请求阶段约束优先费，不提高
现有费用上限。新增凭据区分 direct/shared 并绑定金库和费用账户，旧凭据默认 shared。

- [Jupiter V2 接口定义](https://github.com/jup-ag/docs/blob/main/openapi-spec/swap/v2/swap.yaml)
- [Order 的优先费与 maxCap 参数](https://developers.jup.ag/docs/api-reference/swap/order)
- [Jupiter 的 V2 指令公告与链上 IDL 入口](https://t.me/s/jup_dev/146)
- [Solana simulateTransaction](https://solana.com/docs/rpc/http/simulatetransaction)
- [Solana SyncNative 与 WSOL](https://solana.com/docs/tokens/basics/sync-native)
- [Solana 关闭代币账户与退回租金](https://solana.com/docs/tokens/basics/close-account)
- [Whirlpool SwapV2 的官方账户定义](https://github.com/orca-so/whirlpools/blob/main/programs/whirlpool/src/instructions/v2/swap.rs)
- [Token-2022 扩展布局](https://github.com/solana-program/token-2022/blob/main/interface/src/extension/mod.rs)
- [TransferHook 的 program ID 与状态定义](https://github.com/solana-program/token-2022/blob/main/interface/src/extension/transfer_hook/mod.rs)

`tests/solana_trading/test_semantic_validation.py` 和 `test_extended_validation.py` 使用合成账户、真实二进制消息和
隔离 RPC 测试额外转账、授权修改、未知 signer / writable account、恶意地址表、
币种和收款人替换、数量和费用篡改、模拟错误、过期和重放、链上结果不符及钱包暂停。
本地实测只读取报价、获取未签名交易并模拟，没有为用户签名或广播交易。
