"""Narrow, evidence-bound explanations of mint and account authority fields.

This does not query an account, resolve a symbol, or authorize an operation.
Uncertain scope or evidence falls through to the normal assistant pipeline.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

import base58


_PUBLIC_KEY = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")
_MINT_AUTHORITY = re.compile(r"增发|mint[ _-]?authority", re.I)
_FREEZE_AUTHORITY = re.compile(r"冻结|freeze[ _-]?authority", re.I)
_ACCOUNT_DELEGATE = re.compile(r"\bdelegate\b|账户级授权|普通(?:的)?(?:代理|授权)", re.I)
_EVIDENCE_QUESTION = re.compile(r"证明|证据|核对|检查|查询|解释|是否|状态|\b(?:prove|evidence|check|explain|status)\b", re.I)
_OPERATION = re.compile(
    r"撤销|取消授权|恢复授权|重新授权|授权给|关闭权限|放弃权限|"
    r"签名|提交|广播|发送交易|买入|卖出|兑换|"
    r"\b(?:revoke|approve|set[ _-]?authority|sign|submit|broadcast|swap|buy|sell)\b",
    re.I,
)
_NEGATIVE_PREFIX = re.compile(
    r"(?:不要|别|无需|不用|不需要|暂不|先不|不能|禁止|"
    r"\bdo\s+not\b|\bdon['’]t\b|\bwithout\b|\bnever\b)[^，,。；;！？!?\n]{0,16}$",
    re.I,
)
_OTHER_SCOPE = re.compile(r"余额|持仓|价格|流动性|收益|跨链|\b(?:balance|price|liquidity|profit|bridge)\b", re.I)
_AUTHORITY_FIELDS = ("mint_authority_disabled", "freeze_authority_disabled")


def _requested_mint(message: str) -> str | None:
    if not all(pattern.search(message) for pattern in (
        _MINT_AUTHORITY, _FREEZE_AUTHORITY, _ACCOUNT_DELEGATE, _EVIDENCE_QUESTION,
    )) or _OTHER_SCOPE.search(message):
        return None
    # A negative safety instruction is compatible with an evidence question;
    # a separate affirmative revoke/restore/sign command is not.
    for clause in re.split(r"[，,。；;！？!?\n]|但是|但|而是|不过|\bbut\b", message, flags=re.I):
        for operation in _OPERATION.finditer(clause):
            if not _NEGATIVE_PREFIX.search(clause[:operation.start()]):
                return None
    keys = set(_PUBLIC_KEY.findall(message))
    if len(keys) != 1:
        return None
    mint = keys.pop()
    try:
        return mint if len(base58.b58decode(mint)) == 32 else None
    except (ValueError, TypeError):
        return None


def _not_successful(status: Any) -> bool:
    # Missing metadata is normal for production last_tool_results. If present,
    # only success is accepted; unknown/malformed statuses fail closed too.
    return status is not None and status != "success"


def _single_inspect_evidence(tool_results: Iterable[dict[str, Any]], mint: str) -> dict[str, Any] | None:
    try:
        rows = list(tool_results)
    except TypeError:
        return None
    # Do not hide errors, multiple assets, or more specific account evidence
    # from another tool behind this mint-only explanation.
    if len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    if row.get("name") != "inspect_solana_token_risk":
        return None
    if row.get("error") or row.get("ok") is False or _not_successful(row.get("status")):
        return None
    payload = row.get("result")
    if _not_successful(getattr(payload, "status", None)):
        return None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        return None
    if payload.get("error") or payload.get("errors") or _not_successful(payload.get("status")):
        return None
    if any(payload.get(key) for key in ("tokens", "candidates", "token_account", "token_accounts")):
        return None
    technical = payload.get("technical_check")
    if isinstance(technical, dict) and (
        technical.get("error") or technical.get("errors") or technical.get("ok") is False
        or _not_successful(technical.get("status"))
    ):
        return None
    token = payload.get("token")
    if not isinstance(token, dict) or token.get("mint") != mint:
        return None
    if token.get("error") or token.get("errors") or _not_successful(token.get("status")):
        return None
    if any(key in token for key in ("delegate", "delegatedAmount", "delegated_amount")):
        return None
    # Exact identity is mandatory. A symbol resolution, including verified
    # symbol selection, is not used as authority evidence by this policy.
    resolution = payload.get("resolution")
    if not isinstance(resolution, dict) or resolution.get("query") != mint:
        return None
    if (resolution.get("method") != "exact_mint"
            or type(resolution.get("candidate_count")) is not int
            or resolution["candidate_count"] != 1):
        return None
    if any(field not in token or (token[field] is not None and type(token[field]) is not bool)
           for field in _AUTHORITY_FIELDS):
        return None
    if "verified" in token and token["verified"] is not None and type(token["verified"]) is not bool:
        return None
    return token


def build_authority_evidence_reply(message: str, tool_results: Iterable[dict[str, Any]]) -> str | None:
    """Explain one exact mint's authority evidence without inventing delegate data.

    Both disabled flags must be present. ``None`` is an explicit unknown, not a
    disabled or retained authority. No tool execution or state mutation occurs.
    """
    if not isinstance(message, str):
        return None
    mint = _requested_mint(message)
    if mint is None:
        return None
    token = _single_inspect_evidence(tool_results, mint)
    if token is None:
        return None
    lines = [f"仅依据本轮成功返回的 mint 检查结果（mint: `{mint}`）说明；尚未额外查询你的 token account。", ""]
    for label, field, authority in (
        ("增发", "mint_authority_disabled", "mint authority"),
        ("冻结", "freeze_authority_disabled", "freeze authority"),
    ):
        value = token[field]
        if value is True:
            explanation = f"该快照标记{label}权限已关闭"
        elif value is False:
            explanation = f"该快照标记{label}权限仍保留，不能说已经关闭；相关操作由对应 {authority} 授权，不是任意代币持有人都能执行"
        else:
            explanation = f"{label}权限状态未知，不能将 null 当作已关闭或仍保留"
        lines.append(f"- `{field}={json.dumps(value)}`：{explanation}。")
    verified = json.dumps(token["verified"]) if "verified" in token else "未提供"
    lines.extend([
        f"- `verified={verified}`：这里只转述工具标记；结果没有给出验证标准，不能据此推断可交易路由、权限已关闭或投资安全。",
        "",
        "普通 delegate 是 token account 级别的授权。本轮没有该账户的 owner、delegate 和 delegatedAmount 数据，无法证明你当前有或没有普通 delegate 授权；mint 权限检查不能替代账户级检查。",
        "ATA 是 token account 的一种，不是所有 token account 都是 ATA。同一钱包可持有同一 mint 的多个 token account；钱包地址、mint 和 Token Program 可用于确定对应 ATA，但不能据此推导出所有普通 token account。",
        "账户证据要求（只读）：提供具体 token account 地址，或通过钱包 owner 与 mint 查询其对应账户列表；核对账户所属 Token Program、mint、owner、delegate 及 delegatedAmount，并记录数据时间。缺账户地址时先确认身份，不能把 mint 地址当作你的 token account；现有工具不支持账户字段时需明确说明，不能假装已经查到。",
        "这里没有撤销或恢复授权、创建交易、签名或广播。",
    ])
    return "\n".join(lines)
