"""Deterministic, pre-routing semantic evidence.

This module deliberately does not select a route, tier, provider, or executor.
It turns one user message into an immutable evidence frame which the existing
control plane can consume before making those decisions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class ToolPolicy(StrEnum):
    """Whether the user explicitly permits tool execution."""

    ALLOW = "ALLOW"
    FORBID = "FORBID"


class SemanticDomain(StrEnum):
    """The target scope inferred without making an execution decision."""

    GENERAL = "GENERAL"
    CAPABILITY = "CAPABILITY"
    EXTERNAL = "EXTERNAL"
    MEMORY = "MEMORY"
    LOCAL_FILE_SYSTEM = "LOCAL_FILE_SYSTEM"
    CONVERSATION = "CONVERSATION"


@dataclass(frozen=True, slots=True)
class SemanticClause:
    """Evidence isolated to a user-request clause."""

    text: str
    domain: SemanticDomain
    capability_operation: str = ""
    external_target: bool = False
    external_freshness_or_source: bool = False
    native_search_veto_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SemanticIntentFrame:
    """Immutable pre-route evidence produced by :func:`analyze_routing_intent`.

    ``route_kind`` is intentionally absent: routing remains the existing
    control plane's authority.  ``mixed_intent`` and ``execution_permitted``
    give that plane a fail-closed input for the mixed-request contract.
    """

    original_text: str
    clauses: tuple[SemanticClause, ...]
    primary_domain: SemanticDomain
    capability_operation: str
    capability_query: str
    capability_id: str
    tool_policy: ToolPolicy
    web_search_forbidden: bool
    external_target_evidence: bool
    external_freshness_or_source_evidence: bool
    native_search_veto_reasons: tuple[str, ...]
    mixed_intent: bool
    execution_permitted: bool
    positive_evidence: tuple[str, ...]
    negative_evidence: tuple[str, ...]
    resolver_version: str = "semantic-precision-v1"

    @property
    def native_search_eligible(self) -> bool:
        """Whether evidence permits the control plane to claim web search."""

        return (
            self.external_target_evidence
            and self.external_freshness_or_source_evidence
            and not self.native_search_veto_reasons
            and self.tool_policy is not ToolPolicy.FORBID
            and not self.mixed_intent
        )


_CAPABILITY_WORDS = (
    "plugin",
    "plugins",
    "capability",
    "capabilities",
    "tool",
    "tools",
    "renderer",
    "provider",
    "插件",
    "能力",
    "工具",
    "渲染器",
    "提供商",
)
_LOCAL_WORDS = ("local file", "local files", "本地文件", "本地档案")
_MEMORY_WORDS = ("my memory", "memory", "我的记忆", "记忆")
_CONVERSATION_WORDS = (
    "chat history",
    "conversation history",
    "聊天记录",
    "对话记录",
)
_EXTERNAL_TARGET_WORDS = (
    "web",
    "internet",
    "online",
    "official",
    "news",
    "weather",
    "price",
    "网络",
    "网上",
    "官网",
    "官方",
    "新闻",
    "天气",
    "价格",
)
_FRESHNESS_OR_SOURCE_WORDS = (
    "latest",
    "recent",
    "today",
    "update",
    "official",
    "source",
    "最近",
    "最新",
    "今天",
    "更新",
    "官方",
    "来源",
)
_TOOL_NEGATION = re.compile(
    r"(?:不要|别|不许|禁止|不要再|do not|don't)\s*(?:调用|使用|用|call|use)?\s*(?:任何|any)?\s*(?:工具|tool|tools)",
    re.IGNORECASE,
)
_WEB_NEGATION = re.compile(
    r"(?:不要|别|不许|禁止|do not|don't)\s*(?:搜索|查|用|search|use)?\s*(?:网络|联网|网页|web|internet|online)",
    re.IGNORECASE,
)


_EXPLAIN_CAPABILITY_ID = re.compile(
    r"\b(?:explain|describe)\s+([a-z][a-z0-9_-]*)\s+(?:availability|capability|support)\b",
    re.IGNORECASE,
)


def analyze_routing_intent(text: str) -> SemanticIntentFrame:
    """Extract deterministic evidence before existing route selection.

    Args:
        text: Raw user message. It is not sent to a model by this function.

    Returns:
        An immutable evidence-only frame for the semantic control plane.
    """

    normalized = " ".join(text.strip().split())
    lowered = normalized.casefold()
    tool_forbidden = bool(_TOOL_NEGATION.search(lowered))
    web_forbidden = bool(_WEB_NEGATION.search(lowered))
    clause_texts = _split_clauses(normalized)
    clauses = tuple(_classify_clause(clause) for clause in clause_texts)
    capability_clauses = [c for c in clauses if c.domain is SemanticDomain.CAPABILITY]
    external_clauses = [c for c in clauses if c.domain is SemanticDomain.EXTERNAL]
    vetoes = tuple(
        dict.fromkeys(
            reason for clause in clauses for reason in clause.native_search_veto_reasons
        )
    )
    if web_forbidden:
        vetoes = (*vetoes, "WEB_SEARCH_FORBIDDEN")
    primary = _primary_domain(clauses)
    operation = capability_clauses[0].capability_operation if capability_clauses else ""
    positive = tuple(
        dict.fromkeys(
            [
                *("CAPABILITY_OBJECT" for _ in capability_clauses),
                *("EXTERNAL_TARGET" for _ in external_clauses),
                *(
                    "EXTERNAL_FRESHNESS_OR_SOURCE"
                    for clause in external_clauses
                    if clause.external_freshness_or_source
                ),
            ]
        )
    )
    negative = tuple(
        dict.fromkeys(
            [
                *(["TOOLS_FORBIDDEN"] if tool_forbidden else []),
                *(["WEB_SEARCH_FORBIDDEN"] if web_forbidden else []),
                *vetoes,
            ]
        )
    )
    return SemanticIntentFrame(
        original_text=normalized,
        clauses=clauses,
        primary_domain=primary,
        capability_operation=operation,
        capability_query=_capability_query(normalized, operation),
        capability_id=_capability_id(normalized, operation),
        tool_policy=ToolPolicy.FORBID if tool_forbidden else ToolPolicy.ALLOW,
        web_search_forbidden=web_forbidden,
        external_target_evidence=bool(external_clauses),
        external_freshness_or_source_evidence=any(
            c.external_freshness_or_source for c in external_clauses
        ),
        native_search_veto_reasons=vetoes,
        mixed_intent=bool(capability_clauses and external_clauses),
        execution_permitted=not tool_forbidden
        and not bool(capability_clauses and external_clauses),
        positive_evidence=positive,
        negative_evidence=negative,
    )


def _split_clauses(text: str) -> tuple[str, ...]:
    """Split sequencing conjunctions without treating one phrase as two tasks."""

    parts = re.split(
        r"(?:[。！？!?；;]|[,，]\s*(?:然后|再|并且|以及)|\s+and\s+(?=latest|recent|official|web|online)|\b(?:then|and then)\b)",
        text,
    )
    return tuple(part.strip(" ，,。；;") for part in parts if part.strip(" ，,。；;"))


def _classify_clause(text: str) -> SemanticClause:
    """Classify a clause's object evidence without choosing execution."""

    lowered = text.casefold()
    without_negated_tools = _TOOL_NEGATION.sub("", lowered)
    if any(word in lowered for word in _LOCAL_WORDS):
        return SemanticClause(
            text,
            SemanticDomain.LOCAL_FILE_SYSTEM,
            native_search_veto_reasons=("LOCAL_QUERY_EXECUTOR_NOT_IMPLEMENTED",),
        )
    if any(word in lowered for word in _CONVERSATION_WORDS):
        return SemanticClause(
            text,
            SemanticDomain.CONVERSATION,
            native_search_veto_reasons=("CONVERSATION_QUERY_EXECUTOR_NOT_IMPLEMENTED",),
        )
    if any(word in lowered for word in _MEMORY_WORDS):
        return SemanticClause(
            text, SemanticDomain.MEMORY, native_search_veto_reasons=("MEMORY_SCOPE",)
        )
    capability = any(word in without_negated_tools for word in _CAPABILITY_WORDS)
    # A named identifier in an availability explanation is catalog evidence even
    # when generic terms such as "plugin" or "tool" are absent.
    capability = capability or bool(_EXPLAIN_CAPABILITY_ID.search(lowered))
    external_target = any(word in lowered for word in _EXTERNAL_TARGET_WORDS)
    fresh_or_source = any(word in lowered for word in _FRESHNESS_OR_SOURCE_WORDS)
    if external_target and fresh_or_source:
        return SemanticClause(
            text,
            SemanticDomain.EXTERNAL,
            external_target=True,
            external_freshness_or_source=True,
        )
    if capability:
        return SemanticClause(
            text,
            SemanticDomain.CAPABILITY,
            capability_operation=_capability_operation(lowered),
        )
    if external_target or ("gemini" in lowered and fresh_or_source):
        return SemanticClause(
            text,
            SemanticDomain.EXTERNAL,
            external_target=True,
            external_freshness_or_source=fresh_or_source,
        )
    return SemanticClause(text, SemanticDomain.GENERAL)


def _capability_operation(text: str) -> str:
    """Map deterministic request verbs to the catalog operation vocabulary."""

    if any(word in text for word in ("explain", "是否可用", "解释", "说明")):
        return "EXPLAIN"
    if any(word in text for word in ("list", "列出", "列举", "有哪些", "显示")):
        return "LIST"
    return "SEARCH"


def _capability_query(text: str, operation: str) -> str:
    """Return a bounded catalog-search query rather than an execution argument."""

    if operation != "SEARCH":
        return ""
    match = re.search(r"(?:search|搜索|查找)\s+(.+)$", text, re.IGNORECASE)
    query = match.group(1).strip() if match else text
    return re.sub(
        r"\s*(?:(?:plugin|plugins|capability|capabilities)\s*|(?:插件|能力|工具)\s*)+$",
        "",
        query,
        flags=re.IGNORECASE,
    ).strip()


def _capability_id(text: str, operation: str) -> str:
    """Extract a simple capability identifier only for explain requests."""

    if operation != "EXPLAIN":
        return ""
    match = re.search(r"(?:explain|解释)\s+([a-z][a-z0-9_-]*)", text, re.IGNORECASE)
    named_match = _EXPLAIN_CAPABILITY_ID.search(text)
    return (named_match or match).group(1) if named_match or match else ""


def _primary_domain(clauses: tuple[SemanticClause, ...]) -> SemanticDomain:
    """Choose a descriptive primary scope; this is not a route decision."""

    return clauses[0].domain if clauses else SemanticDomain.GENERAL
