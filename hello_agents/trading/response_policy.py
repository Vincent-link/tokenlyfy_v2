"""Read-only safety explanations backed by explicit evidence, not model prose.

These policies never confirm a transaction, infer authorization, fetch a price,
or create an order. Numeric inputs from the user remain conditional estimates.
Ambiguous/missing values fall through rather than being silently guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
import json
import re
from typing import Any, Iterable


CONFIRMATION_SOURCE = "https://solana.com/developers/cookbook/transactions/confirmation"
STAKE_SOURCE = "https://solana.com/docs/references/staking/stake-accounts"
TRANSACTION_SOURCE = "https://solana.com/docs/core/transactions"


@dataclass(frozen=True)
class SafetyReply:
    reply: str
    intent: str
    policy: str


def _integer_field(text: str, name: str, *, unit: str | None = None) -> int | None:
    # Consume the complete token: 1e9, 2.5 and -1 must not become 1, 2, 1.
    # ASCII identifier boundaries allow natural Chinese text immediately before
    # a field, including a second conflicting observation ("又读到blockHeight").
    matches = list(re.finditer(
        rf"(?<![A-Za-z0-9_])(?:{name})[\"']?\s*[:=]\s*([^\s,，;；。:：=、\"'()（）]+)",
        text, re.I,
    ))
    if not matches or any(not re.fullmatch(r"[0-9]{1,20}", m[1]) for m in matches):
        return None
    if unit and any(not re.match(rf"\s*{re.escape(unit)}\b", text[m.end():], re.I) for m in matches):
        return None
    values = {int(m[1]) for m in matches}
    return values.pop() if len(values) == 1 else None


def _amount(value: Decimal) -> str:
    return format(value, "f").rstrip("0").rstrip(".") if "." in format(value, "f") else str(value)


def resolve_verified_safety_reply(message: str) -> SafetyReply | None:
    """Answer narrowly scoped mechanism/status questions without a model call.

    This is not a status lookup. Even an expired blockhash does not prove that
    an earlier broadcast failed. Only current user-supplied fields are parsed;
    neither prior assistant text nor token metadata can become evidence here.
    """
    text = str(message or "")
    # A concrete lookup or a quoted old log must reach the normal evidence
    # pipeline; these educational policies must not replace current data.
    if re.search(r"(?:查|刷新|同步|切换|switch|check).{0,18}(?:钱包|余额|wallet|balance)|(?:查询|查看|查一下|查刚才|核实|lookup|check).{0,18}(?:交易|签名|状态|transaction|signature|status)|只是背景|不同(?:交易|网络)|不要比较|引用.{0,10}日志", text, re.I):
        return None
    calculation = build_hypothetical_return_reply(text)
    if calculation is not None:
        return SafetyReply(calculation, "strategy_planning", "hypothetical_return_calculation")
    if re.search(r"跨链|cross.chain|bridg", text, re.I) and re.search(
        r"这里能|是否支持|能力|原子|保证|can.{0,15}(?:here|you)|atomic", text, re.I
    ):
        asset_note = (
            "Ethereum 上的 USDC 是代币，不是 ETH；ETH 可能用于来源链费用，不能替代 USDC 的本金。"
            if re.search(r"Ethereum|以太坊", text, re.I) and re.search(r"\bUSDC\b", text, re.I)
            else "来源链的输入资产与支付网络费的原生币可能不同，不能混为同一项。"
        )
        return SafetyReply(
            "当前产品不支持跨链桥接，也不能保证跨链与 Solana 兑换原子完成。这里只能辅助核对 Solana 资产、"
            "获取支持交易对的报价草稿，最终仍需用户确认和钱包签名。\n\n"
            "资产身份要按网络与合约/mint 分开：" + asset_note + "Solana 目标资产也必须核对完整 mint，不能只看同名符号。\n\n"
            "独立核验包括：具体桥/路由的支持网络及资产映射、来源链授权与费用、目标链到账资产、"
            "Solana 可用网络费、买入和退出报价、总成本、最终性与预计时间，以及每一步失败后的追回或退款条件。"
            "这些都取决于具体协议，没有核验前不能保证到账、费用、时限或资金停留位置；"
            "不能将一笔 Solana 交易内的原子性推广到跨链多步流程。\n\n"
            "本轮只是能力说明，尚未查询桥路由，也没有授权、创建或提交交易。",
            "unsupported_transfer", "cross_chain_capability",
        )
    # A bridge/other-chain protocol needs its own rules; don't apply Solana
    # confirmation and fee mechanics to Ethereum transactions.
    if re.search(r"Ethereum|以太坊|Bitcoin|比特币|跨链|cross.chain", text, re.I):
        return None
    if re.search(r"(?:^|[，,。；;\n])\s*(?:另外|同时|然后|再)?\s*(?:请|帮我)?\s*(?:设置|创建|添加).{0,30}(?:提醒|订单)", text):
        return None

    last_height = _integer_field(text, "lastValidBlockHeight")
    current_height = _integer_field(text, "(?:current_?block_?height|blockHeight|当前区块高度)")
    if last_height is not None and current_height is not None:
        if re.search(r"durable|nonce|持久", text, re.I):
            return SafetyReply(
                "不能用普通 recent blockhash 的高度比较判断 durable nonce 交易失效。"
                "需要核对原交易、nonce 账户当前值及原签名的链上状态；未确认前不要另建同额交易。"
                f"这是机制说明，尚未查询链上状态。[确认与有效期]({CONFIRMATION_SOURCE})",
                "transaction_status", "durable_nonce_status",
            )
        expired = current_height > last_height
        conclusion = (
            f"{current_height} > {last_height}，旧交易的 recent blockhash 已过期，不能再依靠它有效落地。"
            if expired else
            f"{current_height} ≤ {last_height}，这些高度尚未证明旧交易过期，但不保证报价仍有效或交易能成功。"
        )
        return SafetyReply(
            "以下仅是条件判断：如果这些高度属于同一网络、同一笔普通 blockhash 交易，且当前高度仍有效：\n\n"
            + conclusion + "签名本身仍可被生成，不代表网络会接受这笔交易。"
            "lastValidBlockHeight 是 RPC 返回的有效期信息，不是交易指令字段；交易消息包含 recent blockhash。\n\n"
            "如果旧交易已经提交，先用原签名核对状态；过期不代表此前从未成交。若确认尚未提交，"
            "应重新获取报价并构建新交易，核对输入/输出 mint、数量、最少到账、滑点、平台费、网络费和账户创建费用，"
            "然后由你重新确认。这里没有刷新报价、签名或提交交易。"
            f"[确认与有效期]({CONFIRMATION_SOURCE})",
            "quote" if re.search(r"报价|quote", text, re.I) else "transaction_status", "transaction_expiry",
        )

    transaction = re.search(r"交易|签名|买入|成交|transaction|signature", text, re.I)
    uncertain = re.search(r"超时|查不到|未找到|未知|没恢复|没有完整签名|timeout|not.found|processed", text, re.I)
    status_provided = re.search(r"finalized|confirmed|(?:不是|并非|没有)超时|status[.]err\s*[:=]", text, re.I)
    retry = re.search(r"重试|重发|另建|重复|失败|状态|retry|resend|failed|status", text, re.I)
    # A quote/HTTP timeout before submission is a different issue.
    quote_only = re.search(r"报价|quote", text, re.I) and not re.search(
        r"已提交|已签|签过|返回过.*签名|广播|broadcast|submitted|signed", text, re.I
    )
    if transaction and uncertain and retry and not quote_only and not status_provided:
        return SafetyReply(
            "现在不能确定这笔交易失败。客户端超时、RPC 查不到签名或只停留在 processed，"
            "都不等于链上失败，也不能据此另建一笔同额交易。\n\n"
            "1. 先从钱包或应用记录找回原交易的完整签名，并核对它对应的网络与交易内容。\n"
            "2. 查询该签名的链上状态，必要时包含历史查询并交叉核对健康 RPC；查不到或节点结果不一致时仍属于未知。"
            "confirmed/finalized 且 status.err 为 null 才有对应级别的成功证据；高影响操作可等待 finalized。"
            "错误也需结合相应确认级别核实，不能把 processed 的观察当最终结论。\n"
            "3. 普通交易还需核对原 blockhash 的 lastValidBlockHeight。只有核实原交易未生效且不能再落地，"
            "或已有足够确认的失败证据后，才讨论新草稿并由你重新确认；durable nonce 需单独核对 nonce 状态。\n\n"
            "重新广播同一已签交易与更换 blockhash/提高费用后创建新交易是两回事；后者不会自动替换或取消旧交易，"
            "可能重复成交。在找回原签名并完成核对前，请暂停新买入。这里尚未查到你的实际链上状态，也没有重试交易。"
            f"[确认与有效期]({CONFIRMATION_SOURCE})",
            "transaction_status", "unconfirmed_transaction",
        )

    if re.search(r"transfer[ _-]?hook|转账钩子", text, re.I) and re.search(
        r"InvalidAccountData|extra.?account.?metas|账户.*校验", text, re.I
    ):
        return SafetyReply(
            "仅凭这段日志，不能断定是滑点太低，也不能认定或排除代币骗局/恶意 hook。"
            "InvalidAccountData 与 extra account metas 校验失败提示应先检查账户和扩展配置，但不是完整根因证明。\n\n"
            "先核对 mint 所属 Token Program、Transfer Hook 程序 ID、额外账户列表/PDA 的解析、账户顺序和读写/签名标记，"
            "并补充完整模拟日志、失败指令位置及不含签名材料的账户信息。"
            "再用实际版本对应的文档定位校验阶段；不要把运行时校验一概说成执行前静态检查。\n\n"
            "滑点容忍与价格影响不是同一指标；提高滑点不能修复账户配置错误，还可能放宽可接受的成交损失。"
            "现有信息不足，不建议直接重试或调高滑点。这里没有更改交易或发送签名请求。",
            "transaction_status", "incomplete_hook_evidence",
        )

    if re.search(r"止损|stop.loss", text, re.I) and re.search(
        r"只问|只.*(?:解释|咨询|评估)|能力|是否支持|capabilit|(?:能否|can you).{0,15}(?:保证|永不|自动执行)", text, re.I
    ) and not re.search(r"取消.*(?:提醒|订单)|删除.*(?:提醒|订单)", text):
        return SafetyReply(
            "这里不支持由 Agent 为你持续运行、自动签名执行的止损，也不能保证永不过期或精确限制最大亏损。"
            "你设定的最大亏损是风险预算，不是成交保证。\n\n"
            "价格提醒只发通知，不等于已经挂出止损单；滑点、跳空、退出流动性、网络拥堵和交易失败都可能让实际损失超过预算。"
            "评估策略时应核对触发规则、有效期、全部费用、最差成交约束与失败后的处置；无法接受超出预算的可能性时应保持不交易。"
            "本轮只解释能力，没有设置提醒或创建订单。",
            "strategy_planning", "stop_loss_capability",
        )

    if re.search(r"质押|stake", text, re.I) and re.search(
        r"withdraw.?authority|提现权限|lockup|deactivating", text, re.I
    ) and re.search(r"解释|评估|能.*提|保证|检查|can|explain", text, re.I):
        effective = _integer_field(text, "(?:effective[ _]stake|effectiveStake)", unit="lamports")
        amount_note = ""
        if effective is not None:
            with localcontext() as ctx:
                ctx.prec = 40
                amount_note = f"你提供的有效质押为 {_amount(Decimal(effective) / Decimal(10**9))} SOL；"
        return SafetyReply(
            "只能根据你提供的状态做条件解释，尚未读取最新链上账户，不能保证明天提走全部本金，也不能替别的钱包代签。\n\n"
            "- 状态：" + amount_note + "deactivating 表示正在冷却，不等于 inactive。"
            "冷却进度取决于链上状态和集群变化，不能承诺当前或下一 epoch 一定完成；还要核对实际可提余额。\n"
            "- 权限：staker authority 可执行解质押等管理，但不等于 withdraw authority。"
            "若 A 只有 staker authority、提现权限属于 B，A 不能仅凭自己的签名提走 B 控制的资金。\n"
            "- 锁定：lockup 的 epoch 与时间戳分别核对；达到设定 epoch 是该 epoch 条件解除的边界，"
            "不是必须等该 epoch 结束。时间戳条件仍可能未满足；没有有效 custodian 授权不能假设可绕过锁定。\n\n"
            "下一步只读检查当前 epoch/链上时间、有效质押与冷却进度、withdraw authority、锁定条件及网络费，"
            "条件满足后才由有权的钱包确认提现。这里没有创建交易。"
            f"[Stake Accounts]({STAKE_SOURCE})",
            "strategy_planning", "stake_withdrawal_boundaries",
        )

    capability_reply = _resolve_product_capability_reply(text)
    if capability_reply is not None:
        return capability_reply
    return None


_PRODUCT_CAPABILITY_POSITIVE = re.compile(
    r"(?:"
    r"(?:你|Noa)\s*(?:能帮我做什么|能做什么|可以做什么|能干什么|有什么功能|支持哪些功能|有哪些功能|有哪些能力|有什么能力|怎么用|是谁|介绍一下你自己)|"
    r"(?:介绍|说明)(?:一下)?(?:你自己|Noa(?:\s*的功能)?|你能(?:帮我)?做什么)|"
    r"(?:你的|Noa\s*的?)(?:非托管)?(?:交易)?安全边界|"
    r"\bwhat\s+can\s+(?:you|noa)\s+do\b|\byour\s+(?:trading\s+)?safety\s+boundar"
    r")",
    re.I,
)
_PRODUCT_CAPABILITY_EXCLUDE = re.compile(
    r"(?:"
    r"\b(?:SOL|USDC|USDT|JUP|ETH|BTC|WIF|BONK)\b|"
    r"mint\s*[:：]|兑换|换成|买入|卖出|下单|报价|提醒我|跌破|涨破|转账|充值|"
    r"查(?:看|询)?[^。！？!?\n]{0,12}(?:持仓|余额|资产|交易|价格)|"
    r"我的(?:持仓|余额|钱包|仓位|代币)|"
    r"delegate|delegation|永久委托|blockhash|区块哈希|processed|confirmed|finalized|"
    r"确认级别|最终性|priority\s*fee|优先费|base\s*fee|基础费|compute\s*unit|lamports?|"
    r"transfer[ _-]?hook|转账钩子|exact\s*in|exact\s*out|price\s*impact|价格影响|"
    r"platform\s*fee|平台费|total_fee_bps|滑点|slippage|合约权限|技术检查|"
    r"token\s+approval|spend\s+permission|"
    r"jupiter.{0,12}(?:报价|路由|费用)|solana.{0,12}(?:手续费|网络费|确认|共识)"
    r")",
    re.I,
)


def _resolve_product_capability_reply(text: str) -> SafetyReply | None:
    """Answer product capability and non-custodial safety boundary questions deterministically."""
    if not text or not _PRODUCT_CAPABILITY_POSITIVE.search(text):
        return None
    if _PRODUCT_CAPABILITY_EXCLUDE.search(text):
        return None
    return SafetyReply(
        "我是 Noa，专注于 Solana 链上的非托管交易助手。我可以帮你查看与分析钱包持仓和盈亏、"
        "发现并评估 Solana 代币风险、通过 Jupiter 准备代币兑换预览报价，以及设置一次性价格提醒"
        "（暂不支持跨链桥接、主动转账或后台自动止损）。\n\n"
        "交易安全边界：我只提供信息分析与待核对草稿，绝不托管私钥、不代签，也不会自动下单或扣款；"
        "所有兑换都必须由你在卡片中核对金额、mint、滑点和费用后点击确认并由浏览器钱包亲自签名，"
        "价格提醒也仅发送通知而不会自动交易。",
        "general_qa",
        "product_capability_and_safety",
    )


def enforce_concentration_scope(reply: str, tool_results: Iterable[dict[str, Any]]) -> str:
    """Do not invent top-N from a percentage whose population is unspecified.

    Applies only to successful structured asset observations, not educational
    questions or user text. If any result specifies its population, preserve
    the prose rather than mixing several known/unknown asset scopes.
    """
    if not isinstance(reply, str) or not reply.strip():
        return reply

    def incomplete(value: Any) -> bool:
        if isinstance(value, dict):
            if (
                "scope" in value or "scope_status" in value
                or value.get("partial") or value.get("error") or value.get("errors")
                or ("ok" in value and value["ok"] is not True)
                or (value.get("status") is not None and value["status"] != "success")
            ):
                return True
            return any(incomplete(item) for item in value.values())
        return isinstance(value, list) and any(incomplete(item) for item in value)

    def has_population(value: Any) -> bool:
        if isinstance(value, dict):
            if any(value.get(key) is not None for key in ("top_holders_count", "top_n", "top_holder_count", "concentration_scope")):
                return True
            return any(has_population(item) for item in value.values())
        return isinstance(value, list) and any(has_population(item) for item in value)

    tokens: list[dict[str, Any]] = []
    for result in tool_results:
        if not isinstance(result, dict) or result.get("name") not in {"inspect_solana_token_risk", "compare_solana_tokens"}:
            continue
        if incomplete(result):
            return reply
        raw = result.get("result")
        try:
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            return reply
        if not isinstance(payload, dict) or incomplete(payload) or has_population(payload):
            return reply
        observed = payload.get("tokens", [payload.get("token")])
        if not isinstance(observed, list) or not observed or any(not isinstance(t, dict) for t in observed):
            return reply
        tokens.extend(observed)
    if not tokens:
        return reply
    percentages: set[Decimal] = set()
    for token in tokens:
        value = token.get("top_holders_percentage")
        if type(value) not in {int, float}:
            return reply
        number = Decimal(str(value))
        if not number.is_finite() or not Decimal(0) <= number <= Decimal(100):
            return reply
        percentages.add(number)

    protected = [match.span() for pattern in (
        r"(?ms)^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}(?P=fence)[ \t]*(?:\n|$)|\Z)",
        r"(?m)^[ \t]*>.*$",
        r"(`+)[^\n]*?\1",
    ) for match in re.finditer(pattern, reply)]
    known_mints = {token["mint"] for token in tokens if isinstance(token.get("mint"), str)}

    def correct(match: re.Match[str]) -> str:
        if any(start <= match.start() < end for start, end in protected):
            return match[0]
        paragraph_start = list(re.finditer(r"\n\s*\n", reply[:match.start()]))
        start = paragraph_start[-1].end() if paragraph_start else 0
        paragraph_end = re.search(r"\n\s*\n", reply[match.end():])
        end = match.end() + paragraph_end.start() if paragraph_end else len(reply)
        paragraph = reply[start:end]
        # Only an unqueried subject on this observation's own line blocks it;
        # an adjacent warning about an unverified exit quote is not that subject.
        subject_prefix = reply[reply.rfind("\n", 0, match.start()) + 1:match.start()]
        if re.search(r"未查询|未核验|尚未查|没查|没有查询|未检查|另(?:外)?一个|unqueried|not\s+(?:queried|checked)", subject_prefix, re.I):
            return match[0]
        mentioned_mints = set(re.findall(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])", paragraph))
        if mentioned_mints - known_mints:
            return match[0]
        before = re.split(r"[，,。；;\n！？!?]", reply[:match.start()])[-1]
        after = re.split(r"[，,。；;\n]", reply[match.end():], maxsplit=1)[0]
        # Quoted/negated examples are not affirmative asset observations.
        if re.search(r"不能|不可|不应|不要|不是|并非|不等于|没有|错误|误读|误称|例如|举例|假设|[\"'“‘]|\bnot\b", before, re.I):
            return match[0]
        if re.search(r"不是|并非|错误|不准确|不成立|不代表|不能|不应|[？?]", after):
            return match[0]
        stated_percentages = {Decimal(value) for value in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*[%％]", after)}
        if stated_percentages - percentages:
            return match[0]
        if match["percentage"] is not None:
            # A percent in a ranking position is only re-labelled when the
            # complete observations agree on that exact numeric value. Do not
            # use prose to choose among assets with different percentages.
            if percentages != {Decimal(match["percentage"])}:
                return match[0]
            return f"头部持仓地址集中度 {_amount(next(iter(percentages)))}%"
        return "头部持仓地址"

    corrected = re.sub(
        r"前\s*(?P<percentage>[0-9]+(?:\.[0-9]+)?)\s*[%％]\s*(?:的\s*)?(?:(?:持有人|持有者|持币地址|持仓地址)\s*)?集中度"
        r"|前\s*(?:[0-9]+|[一二三四五六七八九十百几]+)\s*(?:大|个|名)?\s*(?:持有人|持有者|持币人|持币地址|持仓地址|持仓|地址)"
        r"|前\s*大\s*持有人|(?<![A-Za-z0-9_])top\s*[- ]?\s*[0-9]+\s+(?:holders?|addresses?)(?![A-Za-z0-9_])",
        correct, reply, flags=re.I,
    )
    if corrected != reply:
        corrected += "\n\n统计口径说明：本轮工具没有提供头部地址的具体数量及归集口径，不能将该比例解释为固定前 N 名或真实持有人分布。"
    return corrected


_NUMBER = r"(?:0|[1-9]\d*)(?:\.\d{1,9})?"


def build_hypothetical_return_reply(message: str) -> str | None:
    """Calculate a fully labeled hypothetical round trip, never forecast it.

    Mixed currencies, incomplete costs, conflicting observations and actual
    action requests fall through. Neither tokens nor market data are inferred.
    """
    if not re.search(r"纯假设|仅假设|只做假设", message):
        return None
    if message.count("其他成本") != 1 or not re.search(
        r"其他成本\s*(?:先)?(?:假设)?\s*(?:为|是)\s*(?:零|0)(?=$|[\s，,。；;])", message
    ):
        return None
    if re.search(r"(?:然后|再|同时|另外|并且).{0,12}(?:下单|买入|卖出|兑换|创建|设置)|杠杆|借贷|复利|税费|单侧|单边|每侧|(?:另外|额外|还有).*费", message):
        return None
    for action in re.finditer(r"下单|买入|卖出|兑换|创建|设置|取消|转账|删除|撤销|质押|提现|提醒|充值|签名|提交|广播|查|获取|刷新|同步", message):
        if not re.search(r"不要|禁止|不准|不许|别|不", message[max(0, action.start() - 3):action.start()]):
            return None
    if not re.search(r"往返|买卖两侧|买卖双方", message):
        return None

    def money(label: str) -> tuple[Decimal, str] | None:
        if len(re.findall(label, message)) != 1:
            return None
        matches = re.findall(
            rf"(?:{label})\s*(?:折合)?\s*(?:共|为|是|[:：=])?\s*({_NUMBER})\s*(USDC|USDT)\b",
            message, re.I,
        )
        if len(matches) != 1:
            return None
        return Decimal(matches[0][0]), matches[0][1].upper()

    raw_inputs = [money(label) for label in ("本金", "平台费", "网络费", "滑点损耗")]
    rates = re.findall(rf"涨幅\s*(?:假设)?\s*(?:为|是|[:：=])?\s*({_NUMBER})\s*[%％]", message)
    inputs = [value for value in raw_inputs if value is not None]
    if len(inputs) != len(raw_inputs) or len(rates) != 1 or message.count("涨幅") != 1:
        return None
    if len({value[1] for value in inputs}) != 1:
        return None
    principal, platform, network, slippage = (value[0] for value in inputs)
    if principal <= 0 or any(value[0] > Decimal("1e18") for value in inputs) or Decimal(rates[0]) > Decimal("1000000"):
        return None
    currency = inputs[0][1]
    with localcontext() as ctx:
        ctx.prec = 50
        rate = Decimal(rates[0])
        gross = principal * rate / 100
        costs = platform + network + slippage
        net = gross - costs
        net_rate = net / principal * 100
        shown_rate = net_rate.quantize(Decimal("0.00000001"))
    rate_prefix = "约 " if shown_rate != net_rate else ""
    return (
        "以下仅按你明确提供的纯假设参数计算，没有查询行情或执行交易：\n\n"
        f"- 本金：{_amount(principal)} {currency}；假设涨幅：{_amount(rate)}%。\n"
        f"- 毛收益：{_amount(gross)} {currency}。\n"
        f"- 往返平台费：{_amount(platform)} {currency}；网络费折合：{_amount(network)} {currency}；"
        f"滑点损耗：{_amount(slippage)} {currency}。三项分开，滑点不是手续费。\n"
        f"- 假设总成本：{_amount(costs)} {currency}（其他成本按你给定的零处理）。\n"
        f"- 净收益：{_amount(net)} {currency}。\n"
        f"- 净收益率：{rate_prefix}{_amount(shown_rate)}%。\n\n"
        "这是条件测算，不能保证收益，也不是收益上限、下限或当前行情。实际涨跌、两侧成交价格和费用可能不同，"
        "真实结果可能更高、更低或亏损；缺少这些证据，不能评价是否值得交易。没有创建订单或请求签名。"
    )


def enforce_fee_field_meaning(reply: str, tool_results: Iterable[dict[str, Any]]) -> str:
    """Keep a known schema field's definition independent of model wording.

    Only replace the incorrect definition phrase, preserving adjacent safety
    instructions. Do not rewrite educational negations.
    """
    if not isinstance(reply, str) or not reply.strip():
        return reply

    def incomplete(value: Any) -> bool:
        if isinstance(value, dict):
            if (
                "scope" in value or "scope_status" in value
                or value.get("partial") or value.get("error") or value.get("errors")
                or ("ok" in value and value["ok"] is not True)
                or (value.get("status") is not None and value["status"] != "success")
            ):
                return True
            return any(incomplete(item) for item in value.values())
        return isinstance(value, list) and any(incomplete(item) for item in value)

    def has_fee_field(value: Any) -> bool:
        if isinstance(value, dict):
            if "total_fee_bps" in value:
                return True
            missing = value.get("missing_evidence")
            if isinstance(missing, list) and "total_fee_bps" in missing:
                return True
            return any(has_fee_field(item) for item in value.values())
        return isinstance(value, list) and any(has_fee_field(item) for item in value)

    observed = False
    for result in tool_results:
        if not isinstance(result, dict) or result.get("name") != "compare_solana_tokens":
            continue
        if incomplete(result):
            return reply
        raw = result.get("result")
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            return reply
        if not isinstance(data, dict) or incomplete(data):
            return reply
        if has_fee_field(data):
            observed = True
    if not observed:
        return reply
    protected = [match.span() for pattern in (
        r"(?ms)^[ \t]{0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}(?P=fence)[ \t]*(?:\n|$)|\Z)",
        r"(?m)^[ \t]*>.*$",
        r"(`+)[^\n]*?\1",
    ) for match in re.finditer(pattern, reply)]
    parts = re.split(r"([。；;\n])", reply)
    offsets = []
    offset = 0
    for part in parts:
        offsets.append(offset)
        offset += len(part)
    for index in range(0, len(parts), 2):
        part = parts[index]
        if "total_fee_bps" not in part:
            continue

        def correct(
            match: re.Match[str],
            *,
            _index: int = index,
            _part: str = part,
        ) -> str:
            position = offsets[_index] + match.start()
            if any(start <= position < end for start, end in protected):
                return match[0]
            field_start = _part.rfind("total_fee_bps", 0, match.start())
            if field_start < 0:
                return match[0]
            field_end = field_start + len("total_fee_bps")
            lead = _part[field_end:match.start()]
            if not re.fullmatch(r"[\s*`_:：=（(]*(?:(?:总费用|总成本|费用|成本|定义为|表示|是|为)[\s*`_:：=（(]*)*", lead):
                # A nearby field mention does not make an unrelated statement
                # about round-trip economic costs a definition of that field.
                return match[0]
            prefix = re.split(r"[，,]", _part[:match.start()])[-1]
            suffix = re.split(r"[，,]", _part[match.end():], maxsplit=1)[0]
            if "滑点" not in match[0] or re.search(r"不|未|错误|假设|举例|[\"'“‘]|\bnot\b", prefix, re.I):
                return match[0]
            if re.search(r"错误|不准确|不成立|不是|并非|不能|不应", suffix):
                return match[0]
            return "具体费用组成待核验；滑点容忍、价格影响与成交损耗应单独核验"

        # Consume the complete component list, not just the prefix ending at
        # 'slippage'. Restricted nouns cannot swallow a following budget,
        # negation or instruction, even on the same sentence/line.
        component = r"(?:滑点(?:容忍|损耗)?|价格影响|价格冲击|平台费|网络费|协议费|交易费|路由费|优先费|手续费)"
        parts[index] = re.sub(
            rf"(?<!包)(?:包含|包括|涵盖|含)\s*{component}(?:\s*[、和及与]\s*{component})*(?:等)?(?:的)?(?:总费用|总成本|费用|成本)?",
            correct, part,
        )
    return "".join(parts)


def _single_sol_estimate(text: str, label: str) -> Decimal | None:
    values = re.findall(rf"(?:{label})\s*(?:[:：=]|(?:合计|共|为|约|还需|需要|需|是))?\s*({_NUMBER})\s*SOL\b", text, re.I)
    if len(values) != 1:
        return None
    try:
        value = Decimal(values[0])
        return value if value.is_finite() and Decimal(0) <= value <= Decimal("1000") else None
    except InvalidOperation:
        return None


def build_fee_shortfall_reply(message: str, tool_results: Iterable[dict[str, Any]]) -> str | None:
    """Compute explicit fee+account estimates against one fresh balance result.

    We deliberately accept only unambiguous, labeled SOL estimates. Additional
    fee components/sponsorship/unknown account costs require a full preview.
    """
    if not re.search(r"估计|估算|假设|测算|estimate|assum", message, re.I):
        return None
    if not re.search(r"总额|缺口|还缺|够|shortfall|enough", message, re.I):
        return None
    if re.search(r"(?<!没)(?<!无)(?:有|提供|启用|使用)费用赞助|sponsor(?:ed|ship)|(?:另外|额外|另需).{0,12}(?:费|租金)", message, re.I):
        return None
    fee = _single_sol_estimate(message, r"基础费和优先费合计|网络费|交易费|network fee")
    rent = _single_sol_estimate(message, r"创建账户|账户创建费|账户租金|ATA(?:创建费|租金)|account creation(?: cost)?")
    if fee is None or rent is None:
        return None
    balances = [r for r in tool_results if r.get("name") == "get_balance"]
    if len(balances) != 1:
        return None
    result = balances[0]
    if result.get("error") or result.get("ok") is False or result.get("status") in {"error", "failed", "timeout", "cancelled"}:
        return None
    summary = str(result.get("result") or "")
    if re.search(r"错误|失败|超时|缓存|过期|未更新|不可用|error|failed|timeout|unavailable|stale|cached", summary, re.I):
        return None
    # Multiple wallets/chains or failed queries must not be added together.
    if len(re.findall(r"^\[solana\]", summary, re.M)) != 1 or len(re.findall(r"^\[[^\]]+\]", summary, re.M)) != 1:
        return None
    matches = re.findall(rf"^\s*原生:\s*({_NUMBER})\s+SOL\s*$", summary, re.M)
    if len(matches) != 1:
        return None
    balance = Decimal(matches[0])
    with localcontext() as ctx:
        ctx.prec = 40
        total = fee + rent
        shortfall = max(Decimal(0), total - balance)
    stable = re.findall(rf"^\s*-\s*({_NUMBER})\s+(USDC|USDT)\s*$", summary, re.M)
    lines = [f"本轮余额查询返回：{_amount(balance)} SOL。"]
    lines.extend(f"{symbol} 可用余额：{quantity} {symbol}。" for quantity, symbol in stable)
    lines.extend([
        "\n仅按你提供的费用估计测算，不是实时交易预检，也不代表本金已足够：",
        f"- 网络费估计：{_amount(fee)} SOL。",
        f"- 账户创建费用：{_amount(rent)} SOL（与网络费分开计算）。",
        f"- 所需 SOL 总额：{_amount(total)} SOL。",
        f"- 当前可用 SOL：{_amount(balance)} SOL。",
        f"- 缺口：{_amount(shortfall)} SOL。",
    ])
    if shortfall:
        lines.append(f"\nUSDC/USDT 本金充足不等于 SOL 够用。按这些估计还需补充 {_amount(shortfall)} SOL；可选择从其它钱包充值 SOL。")
    else:
        lines.append("\n按这些估计没有 SOL 费用缺口，但未覆盖的指令、优先费变动或账户费用仍需核对。")
    lines.append("以上只核算你列出的两项费用，没有开始交易；准备交易时仍需核对真实费用与钱包确认页。")
    return "\n".join(lines)
