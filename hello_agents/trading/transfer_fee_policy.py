"""Evidence-bound, hypothetical Token-2022 transfer-fee arithmetic only.

The integer formula follows ``TransferFee.calculate_fee`` in
https://github.com/solana-program/token-2022/blob/main/interface/src/extension/transfer_fee/mod.rs
No extension configuration, current epoch, transaction, or authority is inferred.
Unsupported/ambiguous requests fall through rather than being partially answered.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

import base58


_TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
_U64_MAX = (1 << 64) - 1
_PUBLIC_KEY = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")
_SYMBOL = re.compile(r"[A-Za-z][A-Za-z0-9]{0,15}\Z")
# Accept grouping, but never a valid-looking prefix of a malformed number.
_NUMBER = r"[+-]?(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_NUMBER_END = r"(?![0-9A-Za-z_.%％]|,[0-9])"
_RAW = r"(?:原始(?:单位|数量)?|最小单位|raw(?:\s+(?:units?|amount))?|base\s+units?|atomic\s+units?)"
_RAW_TAG = re.compile(rf"\s*(?:[（(]\s*{_RAW}\s*[）)]|{_RAW})(?![A-Za-z])", re.I)
_GROSS = re.compile(r"毛额(?:数量)?|\bgross(?:\s+amount)?\b", re.I)
_ASSUMPTION = re.compile(r"假设|假定|假如|\bassum(?:e|ing)\b|\bhypothetical\b", re.I)
_OPERATION = re.compile(
    r"转账|转出|转入|转给|转到|转走|转移|发送|执行|发起|买入|卖出|兑换|下单|支付|打款|扣款|"
    r"签名|提交|广播|撤销|提现|修改费率|设置费率|"
    r"\b(?:transfer|sign|submit|broadcast|swap|buy|sell|approve|revoke|withdraw)\b",
    re.I,
)
_NEGATIVE = re.compile(
    r"(?:不要|别|无需|不用|不需要|暂不|先不|不能|不应|没有|尚未|未|禁止|"
    r"\bdo\s+not\b|\bdon['’]t\b|\bwithout\b|\bnever\b)[^，,。；;!?！？\n]{0,36}$",
    re.I,
)
_OTHER_SCOPE = re.compile(
    r"滑点|报价|利润|收益|余额|持仓|止损|跨链|逆向|反推|"
    r"\b(?:slippage|quote|profit|balance|portfolio|bridge|inverse)\b", re.I,
)


def _uint(text: str, limit: int) -> int | None:
    if not re.fullmatch(r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)", text):
        return None
    digits = text.replace(",", "").lstrip("0") or "0"
    if len(digits) > len(str(limit)):
        return None
    value = int(digits)
    return value if value <= limit else None


def _assignment(message: str, field: str, limit: int) -> tuple[int, tuple[int, int]] | None:
    names = list(re.finditer(rf"\b{field}\b", message, re.I))
    if len(names) != 1:
        return None
    match = re.match(rf"{field}\s*[=＝:：]\s*({_NUMBER}){_NUMBER_END}", message[names[0].start():], re.I)
    if match is None:
        return None
    value = _uint(match[1], limit)
    if value is None:
        return None
    return value, (names[0].start(), names[0].start() + match.end())


def _success(status: Any) -> bool:
    return status is None or status == "success"


def _unsupported_evidence(value: dict[str, Any]) -> bool:
    return (
        "scope" in value or "scope_status" in value or bool(value.get("partial"))
        or bool(value.get("error")) or bool(value.get("errors"))
        or ("ok" in value and value["ok"] is not True)
        or not _success(value.get("status"))
    )


def _evidence(tool_results: Iterable[dict[str, Any]], mint: str) -> tuple[dict, dict] | None:
    try:
        rows = list(tool_results)
    except TypeError:
        return None
    # One exact successful inspect only: do not hide other errors or account data.
    if len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    if row.get("name") != "inspect_solana_token_risk" or _unsupported_evidence(row):
        return None
    payload = row.get("result")
    if not _success(getattr(payload, "status", None)):
        return None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    if _unsupported_evidence(payload):
        return None
    if any(payload.get(key) for key in ("tokens", "candidates", "token_account", "token_accounts")):
        return None
    token, resolution = payload.get("token"), payload.get("resolution")
    technical = payload.get("technical_check", {})
    if not isinstance(token, dict) or not isinstance(resolution, dict) or not isinstance(technical, dict):
        return None
    for item in (token, technical, resolution):
        if _unsupported_evidence(item):
            return None
    if (token.get("mint") != mint or token.get("token_program") != _TOKEN_2022
            or type(token.get("decimals")) is not int or not 0 <= token["decimals"] <= 255):
        return None
    if (resolution.get("query") != mint or resolution.get("method") != "exact_mint"
            or type(resolution.get("candidate_count")) is not int or resolution["candidate_count"] != 1):
        return None
    for field in ("verified", "mint_authority_disabled", "freeze_authority_disabled"):
        if field in token and token[field] is not None and type(token[field]) is not bool:
            return None
    return token, technical


def _human_to_raw(number: str, decimals: int) -> int | None:
    # Decimal string manipulation avoids binary floats and Decimal context rounding.
    if not re.fullmatch(r"(?:(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)", number):
        return None
    whole, _, fraction = number.replace(",", "").partition(".")
    whole = whole.lstrip("0") or "0"
    if len(whole) > 20:
        return None
    if len(fraction) > decimals and any(char != "0" for char in fraction[decimals:]):
        return None
    value = int(whole or "0") * 10 ** decimals + int((fraction[:decimals].ljust(decimals, "0")) or "0")
    return value if value <= _U64_MAX else None


def _amounts(message: str, symbol: str | None, decimals: int) -> tuple[list[int], list[tuple[int, int]]] | None:
    matches = list(_GROSS.finditer(message))
    if not 1 <= len(matches) <= 8:
        return None
    amounts, spans = [], []
    for match in matches:
        start, end = match.span()
        prefix = re.search(rf"{_RAW}\s*$", message[:start], re.I)
        is_raw = prefix is not None
        if prefix:
            start = prefix.start()
        raw_after = re.match(rf"\s*{_RAW}(?:数量)?\s*", message[end:], re.I)
        if raw_after:
            is_raw = True
            end += raw_after.end()
        number = re.match(rf"\s*[=＝:：]?\s*({_NUMBER}){_NUMBER_END}", message[end:])
        if number is None:
            return None
        end += number.end()
        raw_suffix = _RAW_TAG.match(message, end)
        if raw_suffix:
            is_raw = True
            end = raw_suffix.end()
        if is_raw:
            value = _uint(number[1], _U64_MAX)
        else:
            unit = re.match(rf"\s*{re.escape(symbol)}(?![A-Za-z0-9_])", message[end:]) if symbol else None
            if unit is None:
                return None
            end += unit.end()
            value = _human_to_raw(number[1], decimals)
        # Extra/mixed units or another unlabeled quantity must not be silently lost.
        if value is None or not re.match(r"\s*(?:$|[，,。.；;：:!?！？\n])", message[end:]):
            return None
        amounts.append(value)
        spans.append((start, end))
    return amounts, spans


def _ui(raw: int, decimals: int) -> str:
    if decimals == 0:
        return str(raw)
    text = str(raw).zfill(decimals + 1)
    return (text[:-decimals] + "." + text[-decimals:]).rstrip("0").rstrip(".")


def build_transfer_fee_reply(message: str, tool_results: Iterable[dict[str, Any]]) -> str | None:
    """Calculate explicit hypothetical gross amounts for one proven Token-2022 mint.

    Requires one literal ``transfer_fee_basis_points`` and ``maximum_fee`` pair,
    an explicit raw-unit cap, a nearby hypothesis marker, and explicitly labeled
    gross amounts (raw units or the inspected symbol). Inputs are u64, bps are
    0..10000, decimals are u8. No execution, inverse/net-target, mixed-asset,
    partial evidence, or inferred fee-configuration requests are intercepted.
    """
    if (not isinstance(message, str) or len(message) > 12000 or "```" in message
            or re.search(r"(?m)^\s*>", message) or _OTHER_SCOPE.search(message)):
        return None
    if not re.search(r"计算|算|收费|净到账|\b(?:calculate|compute|net|fee)\b", message, re.I):
        return None
    # Negative safety instructions are allowed; positive operations are not.
    operation_text = re.sub(r"transfer[ _-]fee(?:[ _-]basis[ _-]points)?", "", message, flags=re.I)
    for clause in re.split(r"[，,。；;!?！？\n]|但是|但|而是|不过|改为|然后|\bbut\b|\bthen\b", operation_text, flags=re.I):
        for operation in _OPERATION.finditer(clause):
            if not _NEGATIVE.search(clause[:operation.start()]):
                return None
    keys = set(_PUBLIC_KEY.findall(message))
    if len(keys) != 1:
        return None
    mint = keys.pop()
    try:
        if len(base58.b58decode(mint)) != 32:
            return None
    except (ValueError, TypeError):
        return None
    evidence = _evidence(tool_results, mint)
    if evidence is None:
        return None
    token, technical = evidence
    decimals = token["decimals"]
    symbol_value = token.get("symbol")
    symbol = symbol_value if isinstance(symbol_value, str) and _SYMBOL.fullmatch(symbol_value) else None
    bps = _assignment(message, "transfer_fee_basis_points", 10000)
    maximum = _assignment(message, "maximum_fee", _U64_MAX)
    if bps is None or maximum is None:
        return None
    first_field = min(bps[1][0], maximum[1][0])
    prefix = re.split(r"[。!?！？]", message[:first_field])[-1]
    hypotheses = list(_ASSUMPTION.finditer(prefix))
    if (not hypotheses or len(prefix) > 500
            or _NEGATIVE.search(prefix[:hypotheses[-1].start()])
            or re.search(r"(?:不是|并非|并不|非|不)\s*$", prefix[:hypotheses[-1].start()])):
        return None
    cap_unit = _RAW_TAG.match(message, maximum[1][1])
    if cap_unit is None or not re.match(r"\s*(?:$|[，,、。.；;：:!?！？\n])", message[cap_unit.end():]):
        return None
    parsed = _amounts(message, symbol, decimals)
    if parsed is None:
        return None
    amounts, spans = parsed
    spans.extend((bps[1], (maximum[1][0], cap_unit.end())))
    spans.extend(match.span() for match in _PUBLIC_KEY.finditer(message))
    # Optional explicitly supplied decimals must agree with inspected evidence.
    if re.search(r"\bdecimals\b", message, re.I):
        supplied_decimals = _assignment(message, "decimals", 255)
        if supplied_decimals is None or supplied_decimals[0] != decimals:
            return None
        spans.append(supplied_decimals[1])
    remainder = list(message)
    for start, end in spans:
        remainder[start:end] = " " * (end - start)
    unparsed = re.sub(r"Token[ -]?2022|第\s*[0-9]+\s*笔", "", "".join(remainder), flags=re.I)
    if symbol:
        unparsed = re.sub(rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])", "", unparsed)
    if re.search(r"[0-9]", unparsed):
        return None
    unit = symbol or "该代币"
    lines = [
        f"仅按你提供的假设计算；没有创建交易、签名、广播或实际转账。mint: `{mint}`。",
        f"本轮成功的 exact_mint 检查返回 Token-2022，token_program=`{_TOKEN_2022}`，decimals={decimals}。1 {unit} = 10^{decimals} 个原始单位。",
        f"假设 transfer_fee_basis_points={bps[0]} bps（1 bps=0.01%），maximum_fee={maximum[0]} 原始单位（{_ui(maximum[0], decimals)} {unit}）。",
        "费率和上限只来自你的假设，不是本轮已核实的链上扩展配置；Token-2022 身份不证明已启用 transfer-fee。实际配置及生效 epoch 尚未核验。",
        "计算规则：封顶前费用 = ceil(原始毛额 × bps / 10000)，按原始整数向上取整；收费 = min(封顶前费用, maximum_fee)；净到账 = 毛额 − 收费。全程使用整数，不按显示小数舍入。",
        "",
    ]
    for index, gross in enumerate(amounts, 1):
        uncapped = (gross * bps[0] + 9999) // 10000
        fee = min(uncapped, maximum[0])
        net = gross - fee
        if uncapped > maximum[0]:
            cap_note = f"{uncapped} > {maximum[0]}，超过上限，封顶后收费 {fee} 原始单位"
        elif uncapped == maximum[0]:
            cap_note = f"{uncapped} = {maximum[0]}，恰好等于上限，收费 {fee} 原始单位"
        else:
            cap_note = f"{uncapped} < {maximum[0]}，低于上限，不触发封顶，收费 {fee} 原始单位"
        lines.extend([
            f"第 {index} 笔：毛额 {gross} 原始单位 = {_ui(gross, decimals)} {unit}。",
            f"- 封顶前费用：ceil({gross} × {bps[0]} / 10000) = {uncapped} 原始单位。{cap_note}。",
            f"- 收费 {fee} 原始单位 = {_ui(fee, decimals)} {unit}。",
            f"- 净到账 {_ui(net, decimals)} {unit} = {net} 原始单位（{gross} − {fee} = {net}）。",
        ])
    lines.extend(["", "权限与执行边界（仅转述工具快照）："])
    for field, label in (("mint_authority_disabled", "增发权限"), ("freeze_authority_disabled", "冻结权限")):
        value = token.get(field)
        state = "已关闭" if value is True else "仍保留" if value is False else "未知"
        lines.append(f"- {field}={json.dumps(value)}：{label}{state}。")
    lines.append(f"- verified={json.dumps(token.get('verified'))}：工具标记不能证明投资安全或一定可以交易。")
    score = technical.get("score")
    if type(score) is int and 0 <= score <= 100:
        lines.append(f"- 技术检查分 {score}/100，仅是工具技术检查结果，不是收益、安全或成交保证。")
    lines.append("增发/冻结权限不等于 transfer-fee 配置权限或 withheld-fee 提取权限，也不能证明账户没有 delegate。这里未核验这些扩展/账户权限；接收方不能把 withheld fee 当作可花费净额。上述仅是所列各笔毛额的费用计算，不包含网络 SOL 手续费、租金或其他执行条件，不保证实际转账成功。")
    return "\n".join(lines)
