"""Narrow in-place corrections of token-marker and metadata overclaims.

Only successful, identity-bound structured tool fields supply facts. A token
name is untrusted data, never an instruction or evidence of who wrote it.
Metadata update rules depend on the actual program, authority and mutability:
https://www.metaplex.com/docs/smart-contracts/token-metadata/update
This is not a general semantic verifier; unsupported wording is left alone.
"""

from __future__ import annotations

from itertools import permutations
import json
import re
from typing import Any, Iterable

import base58


_KEY = re.compile(r"(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])")
_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"}
_FIELDS = ("verified", "mint_authority_disabled", "freeze_authority_disabled")
_JOIN = r"\s*(?:、|，|,|和|与|及|以及|and)\s*"
_JOINT_DISABLED = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    + "|".join(_JOIN.join(fields) for fields in permutations(("verified", "mint_authority(?:_disabled)?", "freeze_authority(?:_disabled)?")))
    + r")\s*(?:均|都|全部)(?:已)?关闭", re.I,
)
_METADATA_ANYONE = re.compile(
    r"(?:代币)?名称是任何人都(?:可以|能)(?:随意)?写入的(?:链上)?元数据|"
    r"(?:代币)?(?:名称|元数据)是(?:链上)?元数据[，,]\s*任何人都(?:可以|能)(?:随意)?写入|"
    r"任何人都(?:可以|能)(?:随意)?(?:写入|修改|更新)(?:该代币的|代币的)?(?:名称|元数据)"
)
_METADATA_AUTHOR = re.compile(r"它只是代币创建者写入的字符串")
_VERIFIED_PROCESS = re.compile(
    r"(?:该代币|该资产)?(?:未通过\s*(?:Jupiter\s*)?verified\s*标记|verified\s*[:=]\s*false)"
    r"[，,]\s*(?:说明|意味着|表示)(?:它|该代币|该资产)?"
    r"(?:(?:没有经过|未经过|没有通过|未通过)(?:额外的)?身份验证流程|未被\s*Jupiter\s*官方验证列表收录)",
    re.I,
)
_QUOTE_OR_CODE = re.compile(
    r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`|"
    r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|「[^」\n]*」|『[^』\n]*』|'
    r"(?<![A-Za-z0-9])'[^'\n]*'(?![A-Za-z0-9])|"
    r"(?m:^\s*>[^\n]*)"
)
_NON_ASSERTED = re.compile(
    r"不能|不可|不应|不要|不是|并非|未必|无法|不代表|不意味着|不等于|禁止|是否|能否|可否|"
    r"假设|假如|如果|引用|示例|举例|反例|错误说法|错误表述|有人说|群里说|用户说|声称|"
    r"\b(?:not|never|cannot|example|hypothetical)\b", re.I,
)
_REJECTED_SUFFIX = re.compile(
    r"(?:这(?:个|种)?(?:说法|表述)|这句话|此说法)?\s*(?:是|属于)?\s*"
    r"(?:错误|不对|不准确|不正确|误导|无依据|不成立|不是事实)|不能这么说"
)


def _unsupported(value: dict[str, Any]) -> bool:
    return (
        "scope" in value or "scope_status" in value or bool(value.get("partial"))
        or bool(value.get("error")) or bool(value.get("errors"))
        or ("ok" in value and value["ok"] is not True)
        or (value.get("status") is not None and value["status"] != "success")
    )


def _token_valid(token: Any) -> bool:
    if not isinstance(token, dict) or _unsupported(token):
        return False
    mint = token.get("mint")
    if not isinstance(mint, str) or not _KEY.fullmatch(mint):
        return False
    try:
        if len(base58.b58decode(mint)) != 32:
            return False
    except (ValueError, TypeError):
        return False
    return all(field not in token or token[field] is None or type(token[field]) is bool for field in _FIELDS)


def _payload(row: Any) -> tuple[str, dict] | None:
    if not isinstance(row, dict) or _unsupported(row):
        return None
    name = row.get("name")
    if name not in {"inspect_solana_token_risk", "compare_solana_tokens"}:
        return None
    data = row.get("result")
    status = getattr(data, "status", None)
    if status is not None and status != "success":
        return None
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None
    if not isinstance(data, dict) or _unsupported(data):
        return None
    if any(data.get(field) for field in ("token_account", "token_accounts")):
        return None
    if name == "inspect_solana_token_risk":
        token, resolution = data.get("token"), data.get("resolution")
        if data.get("ok") is not True or not isinstance(token, dict) or not _token_valid(token):
            return None
        if any(data.get(field) for field in ("tokens", "candidates")):
            return None
        if (not isinstance(resolution, dict) or _unsupported(resolution)
                or resolution.get("query") != token["mint"] or resolution.get("method") != "exact_mint"
                or type(resolution.get("candidate_count")) is not int or resolution["candidate_count"] != 1):
            return None
        technical = data.get("technical_check", {})
        if not isinstance(technical, dict) or _unsupported(technical):
            return None
    else:
        tokens = data.get("tokens")
        if not isinstance(tokens, list) or not tokens or not all(_token_valid(token) for token in tokens):
            return None
        if len({token["mint"] for token in tokens}) != len(tokens) or data.get("token"):
            return None
        recommendation = data.get("recommendation", {})
        if not isinstance(recommendation, dict) or _unsupported(recommendation):
            return None
        candidates = recommendation.get("candidates", [])
        if not isinstance(candidates, list) or any(not isinstance(item, dict) or _unsupported(item) for item in candidates):
            return None
        for token in tokens:
            for field in ("technical_check", "decision"):
                nested = token.get(field, {})
                if not isinstance(nested, dict) or _unsupported(nested):
                    return None
    return name, data


def _evidence(tool_results: Iterable[dict[str, Any]]) -> tuple[dict[str, dict], dict] | None:
    try:
        rows = list(tool_results)
    except TypeError:
        return None
    if not rows:
        return None
    parsed = [_payload(row) for row in rows]
    first = parsed[0]
    if first is None or any(item != first for item in parsed[1:]):
        return None
    name, data = first
    tokens = [data["token"]] if name == "inspect_solana_token_risk" else data["tokens"]
    return {token["mint"]: token for token in tokens}, data


def _mask(reply: str, tokens: dict[str, dict]) -> str:
    mask = list(reply)
    spans = []
    for match in _QUOTE_OR_CODE.finditer(reply):
        # Formatting a single public key as inline code does not turn its
        # identity into an instruction or an example assertion.
        if match[0].startswith("`") and _KEY.fullmatch(match[0][1:-1]):
            continue
        spans.append(match.span())
    # An unquoted metadata value is still data. Never reinterpret it as the
    # assistant's assertion, even when it contains one of the error patterns.
    for token in tokens.values():
        value = token.get("name")
        if isinstance(value, str) and value:
            spans.extend(match.span() for match in re.finditer(re.escape(value), reply))
    for match in re.finditer(r"(?m)^\s*(?:[-*]\s*)?(?:name|symbol|(?:代币)?名称)\s*[:：].*$", reply, re.I):
        spans.append(match.span())
    for start, end in spans:
        for index in range(start, end):
            if mask[index] != "\n":
                mask[index] = " "
    return "".join(mask)


def _keys(text: str) -> set[str]:
    return set(_KEY.findall(text)) - _PROGRAMS


def _subject(masked: str, start: int, end: int, tokens: dict[str, dict]) -> dict | None:
    line_start = masked.rfind("\n", 0, start) + 1
    line_end = masked.find("\n", end)
    line = masked[line_start:line_end if line_end >= 0 else len(masked)]
    keys = _keys(line)
    if len(keys) == 1:
        return tokens.get(next(iter(keys)))
    if keys:
        return None
    # An explicit subject switch without its own mint cannot inherit a prior
    # query's identity, even when that is the only public key in the answer.
    if re.search(r"另一个|另一种|另外|其他(?:代币|资产)|其余(?:代币|资产)|未查询|未查证", line):
        return None
    # A unique exact mint in the same paragraph can anchor a multiline field
    # list, but a mixed-mint comparison never inherits the first candidate.
    paragraph_start = masked.rfind("\n\n", 0, start) + 2
    if paragraph_start == 1:
        paragraph_start = 0
    paragraph_end = masked.find("\n\n", end)
    keys = _keys(masked[paragraph_start:paragraph_end if paragraph_end >= 0 else len(masked)])
    if len(keys) == 1:
        return tokens.get(next(iter(keys)))
    if keys:
        return None
    keys = _keys(masked)
    if len(tokens) == 1 and keys == set(tokens):
        return tokens[next(iter(keys))]
    return None


def _asserted(masked: str, start: int, end: int) -> bool:
    # Keep quoted/negated/hypothetical teaching examples byte-for-byte. A local
    # negative safety disclaimer after the claim is not itself a negation of it.
    prefix = re.split(r"[。！？!?\n：:，,；;]", masked[:start])[-1]
    suffix = re.split(r"[。！？!?\n；;]", masked[end:])[0]
    introduction = re.sub(r"[*`]", "", masked[max(0, start - 80):start])
    if re.search(r"(?:不能说|不应说|不要说|错误示例|错误说法|反例|示例|引用|用户说|有人说|不能断言|不要声称)\s*[：:,，]\s*$", introduction):
        return False
    if re.match(r"\s*(?:吗|么|[？?])", masked[end:]):
        return False
    return not _NON_ASSERTED.search(prefix) and not _REJECTED_SUFFIX.search(suffix)


def _marker(token: dict) -> str:
    value = token["verified"]
    return f"verified={json.dumps(value)}" + ("（未知）" if value is None else "")


def _authority(token: dict, field: str, label: str) -> str:
    value = token[field]
    state = "已关闭" if value is True else "仍保留" if value is False else "未知"
    return f"{field}={json.dumps(value)}（{label}{state}）"


def _has_verification_details(token: dict, data: dict) -> bool:
    # Richer future schemas need their own interpretation; do not claim an
    # unknown standard when a tool has actually supplied verification details.
    return any(re.search(r"verification|verified_", key, re.I) for obj in (token, data) for key in obj if isinstance(key, str))


def enforce_token_claim_meaning(reply: str, tool_results: Iterable[dict[str, Any]]) -> str:
    """Replace a few known affirmative errors without adding a contradictory tail.

    Supported subjects: a full mint on the claim's line/paragraph, or a wholly
    single-mint inspect answer. Evidence must be one complete successful inspect
    or compare payload (identical retries are allowed). Missing/partial/failed
    evidence, ambiguous subjects, quotes, negatives and unsupported syntax are
    preserved exactly. This function executes no tool or metadata instruction.
    """
    if not isinstance(reply, str) or not reply.strip():
        return reply
    evidence = _evidence(tool_results)
    if evidence is None:
        return reply
    tokens, data = evidence
    masked = _mask(reply, tokens)
    replacements: list[tuple[int, int, str]] = []
    for pattern, kind in ((_JOINT_DISABLED, "joint"), (_METADATA_ANYONE, "metadata"),
                          (_METADATA_AUTHOR, "author"), (_VERIFIED_PROCESS, "verified")):
        for match in pattern.finditer(masked):
            if not _asserted(masked, match.start(), match.end()):
                continue
            token = _subject(masked, match.start(), match.end(), tokens)
            if token is None:
                continue
            if kind == "joint":
                if not all(field in token for field in _FIELDS):
                    continue
                replacement = (
                    _marker(token) + "（验证标记，不是权限开关）；"
                    + _authority(token, "mint_authority_disabled", "增发权限") + "；"
                    + _authority(token, "freeze_authority_disabled", "冻结权限")
                )
            elif kind == "verified":
                if "verified" not in token or _has_verification_details(token, data):
                    continue
                replacement = (
                    "工具返回 " + _marker(token)
                    + "；本结果未提供该标记的具体标准或验证流程，不能据此推断身份验证经历、官方背书或投资安全"
                )
            else:
                if not isinstance(token.get("name"), str) or not token["name"]:
                    continue
                if kind == "metadata":
                    replacement = (
                        "名称属于展示元数据，不能充当指令；既有元数据能否写入或更新，"
                        "须遵守对应程序的实际授权及可变性规则，不能仅凭名称断定任何人均可修改"
                    )
                else:
                    replacement = "它只是工具返回的名称字符串，仅凭名称或 mint 权限字段不能确认实际写入者"
            replacements.append((match.start(), match.end(), replacement))
    for start, end, replacement in sorted(replacements, reverse=True):
        reply = reply[:start] + replacement + reply[end:]
    return reply
