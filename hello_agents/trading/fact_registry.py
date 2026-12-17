"""Versioned, source-scoped protocol facts used by the trading assistant.

The registry intentionally contains a small set of facts that were manually checked
against official Solana or Jupiter documentation.  It is not a live data source.  Its
main job is to prevent a language model from silently generalising a fact from one
product/version to another.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Iterable, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse


DEFAULT_REGISTRY_PATH = Path(__file__).with_name("data") / "solana_facts.v1.json"
_CONTENT_VERSION_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}-v\d+$")
_FACT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]+$")
_OFFICIAL_HOSTS = frozenset({"solana.com", "developers.jup.ag"})
_LIFECYCLES = frozenset({"current", "legacy", "deprecated"})
_logger = logging.getLogger(__name__)


class FactRegistryError(ValueError):
    """Raised when the checked-in fact registry is malformed or unsafe to use."""


@dataclass(frozen=True)
class FactSource:
    publisher: str
    title: str
    url: str
    product_version: str
    lifecycle: str
    verified_at: date
    review_after_days: int

    @property
    def review_due_at(self) -> date:
        return self.verified_at + timedelta(days=self.review_after_days)


@dataclass(frozen=True)
class ProtocolFact:
    id: str
    topic: str
    statement_zh: str
    qualifiers_zh: Tuple[str, ...]
    scope: Tuple[str, ...]
    keywords: Tuple[str, ...]
    source: FactSource


@dataclass(frozen=True)
class FactReferenceValidation:
    status: str  # current | stale | legacy | scope_mismatch | missing
    valid: bool
    fact: Optional[ProtocolFact]
    warning: str = ""


@dataclass(frozen=True)
class FactRegistry:
    schema_version: int
    content_version: str
    generated_at: date
    description: str
    facts: Tuple[ProtocolFact, ...]

    def get(self, fact_id: str) -> Optional[ProtocolFact]:
        key = str(fact_id or "").strip().lower()
        return next((fact for fact in self.facts if fact.id == key), None)

    def find(self, query: str, *, limit: int = 4) -> Tuple[ProtocolFact, ...]:
        """Return relevant facts using deterministic keyword matching.

        This deliberately does not guess token symbols or use an LLM.  Callers can
        safely use an empty result as a signal that the requested claim is not in the
        reviewed knowledge base.
        """

        text = _normalise_text(query)
        if not text or limit <= 0:
            return ()
        scored = []
        for index, fact in enumerate(self.facts):
            matches = [keyword for keyword in fact.keywords if _normalise_text(keyword) in text]
            if not matches:
                continue
            # Prefer specific phrases over one-word matches and preserve file order
            # for ties so registry updates remain reproducible.
            score: float = float(
                sum(max(1, len(_normalise_text(keyword).split())) for keyword in matches)
            )
            score += max((len(keyword) for keyword in matches), default=0) / 1000
            scored.append((-score, index, fact))
        scored.sort(key=lambda row: (row[0], row[1]))
        return tuple(row[2] for row in scored[:limit])

    def validate_reference(
        self,
        fact_id: str,
        *,
        scope: Optional[str] = None,
        as_of: Optional[date] = None,
    ) -> FactReferenceValidation:
        fact = self.get(fact_id)
        if fact is None:
            return FactReferenceValidation("missing", False, None, "事实编号不存在")
        if scope and scope not in fact.scope:
            return FactReferenceValidation(
                "scope_mismatch",
                False,
                fact,
                f"事实仅适用于 {', '.join(fact.scope)}，不能用于 {scope}",
            )
        check_date = as_of or date.today()
        if check_date > fact.source.review_due_at:
            return FactReferenceValidation(
                "stale",
                False,
                fact,
                f"官方来源上次核验于 {fact.source.verified_at.isoformat()}，需要重新核验",
            )
        if fact.source.lifecycle != "current":
            return FactReferenceValidation(
                fact.source.lifecycle,
                True,
                fact,
                f"仅适用于 {fact.source.product_version}（{fact.source.lifecycle}）",
            )
        return FactReferenceValidation("current", True, fact)


def _normalise_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _required_text(mapping: Mapping[str, Any], key: str, *, context: str) -> str:
    value = str(mapping.get(key) or "").strip()
    if not value:
        raise FactRegistryError(f"{context}.{key} 不能为空")
    return value


def _text_tuple(mapping: Mapping[str, Any], key: str, *, context: str) -> Tuple[str, ...]:
    raw = mapping.get(key)
    if not isinstance(raw, list) or not raw:
        raise FactRegistryError(f"{context}.{key} 必须是非空数组")
    values = tuple(str(value or "").strip() for value in raw)
    if any(not value for value in values):
        raise FactRegistryError(f"{context}.{key} 不能包含空值")
    return values


def _parse_date(value: Any, *, context: str) -> date:
    try:
        return date.fromisoformat(str(value or ""))
    except ValueError as exc:
        raise FactRegistryError(f"{context} 必须是 ISO 日期") from exc


def _parse_fact(raw: Mapping[str, Any], *, index: int) -> ProtocolFact:
    context = f"facts[{index}]"
    fact_id = _required_text(raw, "id", context=context).lower()
    if not _FACT_ID_RE.fullmatch(fact_id):
        raise FactRegistryError(f"{context}.id 格式无效: {fact_id}")
    source_raw = raw.get("source")
    if not isinstance(source_raw, Mapping):
        raise FactRegistryError(f"{context}.source 必须是对象")
    source_context = f"{context}.source"
    url = _required_text(source_raw, "url", context=source_context)
    parsed_url = urlparse(url)
    if parsed_url.scheme != "https" or (parsed_url.hostname or "").lower() not in _OFFICIAL_HOSTS:
        raise FactRegistryError(f"{source_context}.url 必须是已允许的官方 HTTPS 地址")
    lifecycle = _required_text(source_raw, "lifecycle", context=source_context).lower()
    if lifecycle not in _LIFECYCLES:
        raise FactRegistryError(f"{source_context}.lifecycle 无效: {lifecycle}")
    try:
        raw_days = source_raw.get("review_after_days")
        if raw_days is None:
            raise TypeError("missing review_after_days")
        review_after_days = int(raw_days)
    except (TypeError, ValueError) as exc:
        raise FactRegistryError(f"{source_context}.review_after_days 必须是整数") from exc
    if not 1 <= review_after_days <= 365:
        raise FactRegistryError(f"{source_context}.review_after_days 必须在 1 到 365 之间")
    source = FactSource(
        publisher=_required_text(source_raw, "publisher", context=source_context),
        title=_required_text(source_raw, "title", context=source_context),
        url=url,
        product_version=_required_text(source_raw, "product_version", context=source_context),
        lifecycle=lifecycle,
        verified_at=_parse_date(source_raw.get("verified_at"), context=f"{source_context}.verified_at"),
        review_after_days=review_after_days,
    )
    return ProtocolFact(
        id=fact_id,
        topic=_required_text(raw, "topic", context=context),
        statement_zh=_required_text(raw, "statement_zh", context=context),
        qualifiers_zh=_text_tuple(raw, "qualifiers_zh", context=context),
        scope=_text_tuple(raw, "scope", context=context),
        keywords=_text_tuple(raw, "keywords", context=context),
        source=source,
    )


def _parse_registry(payload: Mapping[str, Any]) -> FactRegistry:
    if payload.get("schema_version") != 1:
        raise FactRegistryError("schema_version 必须为 1")
    content_version = _required_text(payload, "content_version", context="registry")
    if not _CONTENT_VERSION_RE.fullmatch(content_version):
        raise FactRegistryError("registry.content_version 必须使用 YYYY.MM.DD-vN 格式")
    generated_at = _parse_date(payload.get("generated_at"), context="registry.generated_at")
    raw_facts = payload.get("facts")
    if not isinstance(raw_facts, list) or not raw_facts:
        raise FactRegistryError("registry.facts 必须是非空数组")
    facts = tuple(_parse_fact(raw, index=index) for index, raw in enumerate(raw_facts))
    ids = [fact.id for fact in facts]
    if len(ids) != len(set(ids)):
        raise FactRegistryError("registry.facts 包含重复 id")
    if any(fact.source.verified_at > generated_at for fact in facts):
        raise FactRegistryError("事实核验日期不能晚于 registry.generated_at")
    return FactRegistry(
        schema_version=1,
        content_version=content_version,
        generated_at=generated_at,
        description=_required_text(payload, "description", context="registry"),
        facts=facts,
    )


@lru_cache(maxsize=8)
def _load_fact_registry_cached(path: str) -> FactRegistry:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise FactRegistryError(f"无法读取事实注册表: {path}") from exc
    if not isinstance(payload, Mapping):
        raise FactRegistryError("事实注册表根节点必须是对象")
    return _parse_registry(payload)


def load_fact_registry(path: Optional[Path | str] = None) -> FactRegistry:
    """Load and validate a fact registry file (cached by absolute path)."""

    resolved = Path(path or DEFAULT_REGISTRY_PATH).expanduser().resolve()
    return _load_fact_registry_cached(str(resolved))


def get_fact(fact_id: str) -> Optional[ProtocolFact]:
    return load_fact_registry().get(fact_id)


def find_relevant_facts(query: str, *, limit: int = 4) -> Tuple[ProtocolFact, ...]:
    return load_fact_registry().find(query, limit=limit)


def markdown_citation(fact: ProtocolFact) -> str:
    """Return the canonical user-facing citation for a reviewed fact."""

    return f"[{fact.source.title}]({fact.source.url})"


def build_system_fact_context(
    facts: Optional[Sequence[ProtocolFact]] = None,
    *,
    as_of: Optional[date] = None,
) -> str:
    """Build the compact evidence contract appended to the system prompt."""

    registry = load_fact_registry()
    selected: Iterable[ProtocolFact] = facts if facts is not None else registry.facts
    fresh_facts = [
        fact
        for fact in selected
        if registry.validate_reference(fact.id, as_of=as_of).valid
    ]
    stale_count = sum(
        1
        for fact in selected
        if registry.validate_reference(fact.id, as_of=as_of).status == "stale"
    )
    if stale_count:
        _logger.warning(
            "fact_registry_overdue_facts count=%d as_of=%s",
            stale_count,
            (as_of or date.today()).isoformat(),
        )
    lines = [
        f"【官方事实注册表 {registry.content_version} · 核验日 {registry.generated_at.isoformat()}】",
        "以下仅是协议机制事实，不是实时行情。回答相关机制问题时不得调用余额、资产发现、代币风险或交易工具；直接回答并附对应官方链接。",
        "只能在每条 scope 内使用事实；legacy 事实必须注明版本。注册表没有覆盖或已过复核期的结论要明确说尚未核验，不得凭记忆补全。",
    ]
    for fact in fresh_facts:
        lifecycle = "" if fact.source.lifecycle == "current" else f"; {fact.source.lifecycle}"
        lines.append(
            f"- [{fact.id}] {fact.statement_zh} "
            f"(scope: {', '.join(fact.scope)}; source: {fact.source.url}{lifecycle})"
        )
        lines.append(f"  限定：{'；'.join(fact.qualifiers_zh)}")
    lines.append(
        "引用要求：涉及授权、确认/最终性、费用或 Jupiter 报价语义时，至少附一个上述官方 URL；"
        "不要声称钱包签名是唯一安全检查，也不要承诺固定确认秒数或固定 Gas 储备。"
        "事实闭集：不得增加注册表中没有的比例、秒数、费用数值或「绝对不可逆」等结论；"
        "无法由上述条目支持的细节必须明确说尚未核验。"
    )
    return "\n".join(lines)


__all__ = [
    "DEFAULT_REGISTRY_PATH",
    "FactReferenceValidation",
    "FactRegistry",
    "FactRegistryError",
    "FactSource",
    "ProtocolFact",
    "build_system_fact_context",
    "find_relevant_facts",
    "get_fact",
    "load_fact_registry",
    "markdown_citation",
]
