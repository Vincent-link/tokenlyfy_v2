"""Chat UI patterns policy."""

from __future__ import annotations

import re

from hello_agents.trading.ui_contracts import (
    _CHAT_QUOTE_ASSURANCE,
    _DEPOSIT_UI_MARKER,
    _GAS_OR_DEPOSIT_CONTEXT,
    _INLINE_ACTION_HEADING,
    _INLINE_ACTION_LIST_ITEM,
    _UI_ACTION_MARKER,
    _UI_NEGATION_MARKER,
    _UI_SURFACE_MARKER,
    _UNVERIFIED_FEE_RESERVE_LINE,
)


_DEPOSIT_TRIG = re.compile(
    r"充值|二维码|收款|deposit|top\s*up|add\s*funds|展示\s*充值|怎么\s*充|如何\s*充",
    re.I,
)


# 无需 mint 即可安全解析的核心符号；其它资产必须带完整 mint。
_SYM = r"(?:SOL|USDC|USDT|JUP)"

_TOKEN_SYMBOL = r"[A-Za-z0-9._!$-]{1,20}"

_MINT = r"[1-9A-HJ-NP-Za-km-z]{32,44}"


# 自然语言 ExactIn 交易草稿。这里可以接受任意 symbol，但在恢复到精确 mint
# 前绝不生成可执行 swap_intent。数量始终属于输入币，支持“100 个 CATE”。
_CORE_TO_TOKEN_DRAFT = re.compile(
    r"(?:^|[\s，,。；;])(?:我想|请|帮我|直接|现在|重新|再)?\s*"
    r"(?:用|拿|花|把|卖出|改成|改为)\s*(?P<amount>\d+(?:\.\d+)?)\s*"
    r"(?:个|枚|颗)?\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|买|购买|买入)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")",
    re.I,
)

_ALL_TO_TOKEN_DRAFT = re.compile(
    r"(?:^|[\s，,。；;])(?:我想|请|帮我|直接|现在)?\s*(?:把|卖出|兑换|swap|sell)\s*"
    r"(?:"
    r"(?:(?:我)?(?:持有的)?(?:全部|所有(?:的)?|全仓)|all(?:\s+of)?(?:\s+my)?)\s*(?P<input_symbol_1>"
    + _TOKEN_SYMBOL
    + r")"
    r"|"
    r"(?P<input_symbol_2>" + _TOKEN_SYMBOL + r")\s*(?:全部(?:持仓)?|全仓|所有(?:的)?)"
    r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|for|卖成)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")",
    re.I,
)

_LABELED_MINT = re.compile(
    r"\bmint\b(?:\s|\*|_)*(?:地址)?(?:\s|\*|_)*(?:[:：]|\|)\s*[`*_|\s]*("
    + _MINT
    + r")",
    re.I,
)

_PARENTHESIZED_MINT = re.compile(
    r"[（(]\s*(?:mint(?:\s*地址)?\s*[:：]?\s*)?[`*_]*(" + _MINT + r")[`*_]*\s*[）)]",
    re.I,
)

_TRUSTED_ASSET_REF_TOOLS = {
    "discover_solana_assets",
    "inspect_solana_token_risk",
    "compare_solana_tokens",
}

_QUOTE_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:查看|获取|刷新|重新获取)?(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换)?(?:的)?报价(?:预览)?[。.!！]?$",
    re.I,
)

_CONFIRM_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:确认|继续|执行)(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换|订单)?[。.!！]?$",
    re.I,
)

_CANCEL_FOLLOW_UP = re.compile(
    r"^(?:请)?(?:取消|放弃)(?:一下)?(?:这笔|当前|刚才|上一笔)?"
    r"(?:交易|兑换|订单)?[。.!！]?$",
    re.I,
)

_REPEAT_BUY_FOLLOW_UP = re.compile(
    r"^(?:请|帮我|麻烦)?\s*(?:继续|再|重新)\s*"
    r"(?:买|购买|买入)\s*(?:一点|一些|点)?\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")\s*[。.!！]?$",
    re.I,
)

_QUOTE_FOLLOW_UP_EN = re.compile(
    r"^(?:please\s+)?(?:get|check|show|refresh|view)\s+"
    r"(?:(?:this|the|current|latest)\s+)?(?:swap\s+|trade\s+)?quote(?:\s+preview)?[.!?]?$",
    re.I,
)

_CONFIRM_FOLLOW_UP_EN = re.compile(
    r"^(?:please\s+)?(?:confirm|proceed(?:\s+with)?|execute)"
    r"(?:\s+(?:(?:this|the|current)\s+)?(?:swap|trade|order))?[.!?]?$",
    re.I,
)

_CANCEL_FOLLOW_UP_EN = re.compile(
    r"^(?:please\s+)?(?:cancel|abort|discard)"
    r"(?:\s+(?:(?:this|the|current)\s+)?(?:swap|trade|order))?[.!?]?$",
    re.I,
)

_REPEAT_BUY_FOLLOW_UP_EN = re.compile(
    r"^(?:please\s+)?(?:buy|purchase)\s+(?:some\s+)?more\s+"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")[.!?]?$",
    re.I,
)

_PRICE_ALERT_DRAFT_EN = re.compile(
    r"(?:please\s+)?(?:alert|notify)\s+me\s+(?:when|if)\s+"
    r"(?P<symbol>" + _TOKEN_SYMBOL + r")\s+"
    r"(?P<direction>drops?\s+below|falls?\s+below|dips?\s+below|goes?\s+below|below|under"
    r"|rises?\s+above|goes?\s+above|breaks?\s+above|above|over|hits?)\s+"
    r"\$?(?P<threshold>\d+(?:\.\d+)?)\b",
    re.I,
)

_NON_EXECUTION_MARKERS = re.compile(
    r"值不值得|能不能买|是否(?:适合|应该)|该不该|建议|分析|评估|风险|为什么",
    re.I,
)

_PRICE_ALERT_DRAFT = re.compile(
    r"(?:帮我|请|我想|给我|设置|新增|创建)?\s*"
    r"(?:监控|盯住|盯着|关注)?\s*(?P<symbol>" + _TOKEN_SYMBOL + r")\s*"
    r"(?:的)?(?:价格)?[，,\s]*"
    r"(?P<direction>跌破|低于|跌到|降到|涨破|高于|涨到|升到)\s*\$?"
    r"(?P<threshold>\d+(?:\.\d+)?)\s*(?:时|后)?\s*(?:提醒我|通知我|提醒|通知)",
    re.I,
)

_PRICE_ALERT_REQUEST = re.compile(r"提醒|通知|监控|盯住|盯着|价格提醒", re.I)

_PRICE_ALERT_PULLBACK = re.compile(
    r"回调|回落|下跌|跌下来|跌一点|低一点|便宜一点", re.I
)

_PRICE_ALERT_RALLY = re.compile(r"反弹|上涨|涨起来|涨一点|突破|冲高", re.I)

_PRICE_ALERT_NEGATION = re.compile(
    r"(?:不要|不用|无需|不需要|不想|别|勿|禁止|暂不|先不|取消|撤销|关闭|停止)"
    r"[^，,。；;！？!?\n]{0,24}(?:提醒|通知|监控|盯住|盯着)|"
    r"(?:提醒|通知|监控)[^，,。；;！？!?\n]{0,12}(?:不要了|取消|关闭|停止)|"
    r"(?:现在)?(?:不要了|算了|取消吧)[。.!！]?$",
    re.I,
)

_PRICE_ALERT_EDUCATION = re.compile(
    r"(?:如何|怎么|是否支持|能否支持|解释|介绍|讨论|评估|分析|比较)"
    r"[^，,。；;！？!?\n]{0,24}(?:提醒|通知|监控)|"
    r"(?:提醒|通知|监控)[^，,。；;！？!?\n]{0,24}(?:是什么|原理|机制|区别|支持吗|能自动)",
    re.I,
)


NO_SWAP_CARD_SYSTEM_PROMPT = """【本轮界面状态】服务端本轮没有生成兑换交易卡或报价卡。
- 不得声称页面存在「报价气泡」「查看报价」「确认交易」或钱包签名按钮，也不得让用户点击、核对或签署这些不存在的控件。
- 本轮出现的价格或到账数量只能称为估算，不能称为对话内报价或可执行报价。
- 如果用户只是询问盈亏、风险、比较或策略，直接完成分析即可。
- 如果你建议用户进行后续兑换，只能请用户另发一条包含金额、输入资产和输出资产的完整兑换指令；服务端届时会决定是否生成真实交易卡。"""


# 核心符号 ExactIn（中英常见说法）；任意核心组合均可解析。
_SWAP_GENERIC = re.compile(
    r"(?:"
    r"(?:用|把)\s*(?P<a1>\d+(?:\.\d+)?)\s*(?P<in1>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成)\s*(?P<out1>" + _SYM + r")"
    r"|"
    r"(?:swap|exchange)\s*(?P<a2>\d+(?:\.\d+)?)\s*(?P<in2>" + _SYM + r")\s*"
    r"(?:to|for|→|->)\s*(?P<out2>" + _SYM + r")"
    r"|"
    r"(?P<a3>\d+(?:\.\d+)?)\s*(?P<in3>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to|到)\s*(?P<out3>" + _SYM + r")"
    r")",
    re.I,
)


# 两个任意 SPL：双方都必须携带完整 mint。
_MINT_TO_MINT_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,30}?mint\s*[:：]\s*(?P<input_mint>" + _MINT + r")"
    r"[^\n]{0,50}?(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*"
    r"(?P<output_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,30}?mint\s*[:：]\s*(?P<output_mint>" + _MINT + r")",
    re.I,
)


# 核心资产与任意 SPL 互换：非核心一侧必须携带完整 mint。
_CORE_TO_MINT_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _SYM + r")\s*"
    r"(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*(?P<output_symbol>"
    + _TOKEN_SYMBOL
    + r")"
    r"[^\n]{0,40}?mint\s*[:：]\s*(?P<output_mint>" + _MINT + r")",
    re.I,
)

_MINT_TO_CORE_SWAP = re.compile(
    r"(?:用|把)\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<input_symbol>" + _TOKEN_SYMBOL + r")"
    r"[^\n]{0,40}?mint\s*[:：]\s*(?P<input_mint>" + _MINT + r")"
    r"[^\n]{0,50}?(?:换(?:成)?|兑换(?:成)?|兑成|→|->|to)\s*(?P<output_symbol>"
    + _SYM
    + r")",
    re.I,
)


# Markdown「建议」表：| 操作 | 说明 |
_SUGGEST_TABLE = re.compile(
    r"(?:^|\n)#{0,3}\s*建议[^\n]*\n+"
    r"\|[^\n]*操作[^\n]*\|[^\n]*\n"
    r"\|[-:|\s]+\|\n"
    r"((?:\|[^\n]+\|\n?)+)",
    re.I | re.M,
)


# 编号/项目符号选项：1. xxx / 1) xxx / - xxx
_LIST_OPTION = re.compile(
    r"(?m)^(?:\s*(?:\d+[\.\)、]|[-*•])\s+)(.+?)\s*$",
)


# 兑换金额启发式：0.05 SOL → USDC
_AMT_SWAP = re.compile(
    r"(?P<amt>\d+(?:\.\d+)?)\s*(?P<sym>SOL|USDC|USDT|JUP)",
    re.I,
)

_OUT_SYM = re.compile(
    r"(?:换(?:成)?|→|->|to)\s*(?P<out>SOL|USDC|USDT|JUP)|(?P<out2>USDC|USDT|JUP|SOL)",
    re.I,
)


_ACTIONABLE_HINT = re.compile(
    r"换|兑|查|看|展示|充值|分析|解释|说明|核验|核对|清理|关注|买入|配置|自定义|报价|组合|余额|"
    r"portfolio|deposit|swap|usdc|usdt|sol|jup",
    re.I,
)


_NON_ACTION_PREFIX = re.compile(
    r"^(✨\s*)?(不要|别|禁止|直接忽略|无法|没有|流动性|已归零|粉尘|定义|含义|因为|所以)",
)


# 可点击动作绝不能把模板槽位再次作为用户输入发送给 Agent。方括号、花括号、
# 尖括号及中文书名括号在动作中都按未绑定槽位处理；具体链上身份应直接写入
# message/description，而不是让下一轮模型猜测。
_UNRESOLVED_ACTION_SLOT = re.compile(
    r"\[[^\]\n]+\]|\{[^}\n]+\}|<[^>\n]+>|【[^】\n]+】|"
    r"(?:代币名|代币名称|输入代币|输出代币|目标代币|某个?代币|某币|XXX)|"
    r"(?:\?|？)\s*$",
    re.I,
)

_GENERIC_ACTION_TEXT = re.compile(
    r"^(?:请)?(?:查|查询|看|看看|查看)(?:一下)?(?:我的)?(?:最新)?(?:链上)?余额$|"
    r"^(?:请)?(?:看|看看|查|查询)(?:一下)?(?:有)?什么(?:热门|候选)资产$|"
    r"^(?:请)?(?:分析|查看|检查)(?:一下)?(?:我的|当前)?持仓(?:风险)?$|"
    r"^(?:随时)?发消息回来$|^继续对话$|^比较候选资产$",
    re.I,
)

_TRADE_ACTION_HINT = re.compile(r"换|兑|买|卖|swap|exchange", re.I)

_VAGUE_TRADE_AMOUNT = re.compile(
    r"一点|一些|少量|适量|适当|自定义(?:数量|金额)?|\b(?:some|a\s+(?:little|bit(?:\s+of)?)|small\s+amount(?:\s+of)?|custom(?:\s+amount)?)\b",
    re.I,
)
