"""Deterministic high-confidence parser for explicit-memory requests."""

from __future__ import annotations

import re

from .models import MemoryIntent, MemoryIntentResult, Modality
from .normalizer import normalize_explicit_memory_text

_NEGATED = ("不要", "别", "不许", "禁止")
_UNCERTAIN = ("可能", "也许", "大概", "或许", "不确定")
_HYPOTHETICAL = ("假如", "假设", "如果说")
_CONDITIONAL = ("如果", "若", "只要", "除非")
_QUOTED = ("他说", "她说", "他们说", "有人说", "听说")
_UPDATE = ("请更新记忆", "更改为", "改成", "更新为", "旧值不再有效", "以后以新值为准")
_CREATE = ("请记住", "帮我记住", "记住这一点", "以后记得", "记一下", "保存这个")
_HISTORY = ("以前是什么", "之前是什么", "历史", "以前的", "之前的")
_CURRENT = ("是什么", "当前是什么", "现在是什么", "你记得我的", "查询我的记忆")
_UPDATE_GRAMMAR = re.compile(
    r"(?:更新|修改|变更)\s*(?:我的\s*)?[^，。！？?\n]{1,80}?\s*为\s*[^，。！？?\n]{1,120}"
    r"|把\s*[^，。！？?\n]{1,80}?\s*(?:改为|改成)\s*[^，。！？?\n]{1,120}"
    r"|将\s*[^，。！？?\n]{1,80}?\s*更新为\s*[^，。！？?\n]{1,120}"
)


def mutation_signal_present(text: str) -> bool:
    """Return whether text syntactically signals an explicit fact mutation.

    Args:
        text: Raw user text, potentially including synthetic transport markers.

    Returns:
        Whether the text must enter deterministic explicit-memory policy.
    """

    normalized = normalize_explicit_memory_text(text)
    return bool(_UPDATE_GRAMMAR.search(normalized)) or any(
        token in normalized for token in _UPDATE
    )


def _modality(text: str) -> Modality:
    if any(token in text for token in _NEGATED):
        return Modality.NEGATED
    if any(token in text for token in _UNCERTAIN):
        return Modality.UNCERTAIN
    if any(token in text for token in _HYPOTHETICAL):
        return Modality.HYPOTHETICAL
    if any(token in text for token in _CONDITIONAL):
        return Modality.CONDITIONAL
    if any(token in text for token in _QUOTED):
        return Modality.QUOTED
    return Modality.ASSERTED


def parse_explicit_memory_rule(text: str) -> MemoryIntentResult:
    """Classify only high-confidence explicit-memory language without a model.

    Args:
        text: Raw message text, possibly with routing markers.

    Returns:
        A rule result, or ``NONE`` when a structured fallback may be needed.
    """

    normalized = normalize_explicit_memory_text(text)
    modality = _modality(normalized)
    explicit_update = mutation_signal_present(normalized)
    if explicit_update:
        intent = MemoryIntent.UPDATE_FACT
    elif any(token in normalized for token in _CREATE):
        intent = MemoryIntent.CREATE_FACT
    elif any(token in normalized for token in _HISTORY):
        intent = MemoryIntent.QUERY_HISTORY
    elif any(token in normalized for token in _CURRENT) and "我的" in normalized:
        intent = MemoryIntent.QUERY_CURRENT_FACT
    elif "记忆" in normalized or "代号" in normalized:
        intent = MemoryIntent.AMBIGUOUS
    else:
        intent = MemoryIntent.NONE
    if modality is not Modality.ASSERTED and intent in {
        MemoryIntent.CREATE_FACT,
        MemoryIntent.UPDATE_FACT,
    }:
        intent = MemoryIntent.AMBIGUOUS
    if modality is Modality.QUOTED and intent not in {
        MemoryIntent.QUERY_CURRENT_FACT,
        MemoryIntent.QUERY_HISTORY,
    }:
        intent = MemoryIntent.AMBIGUOUS
    fact_key = ""
    new_value = ""
    old_value = ""
    if intent is MemoryIntent.UPDATE_FACT:
        match = _UPDATE_GRAMMAR.search(normalized)
        if match:
            statement = match.group(0)
            key_value = re.search(
                r"(?:更新|修改|变更)\s*(?:我的\s*)?(.+?)\s*为\s*(.+)$"
                r"|把\s*(.+?)\s*(?:改为|改成)\s*(.+)$"
                r"|将\s*(.+?)\s*更新为\s*(.+)$",
                statement,
            )
            if key_value:
                groups = key_value.groups()
                fact_key = (groups[0] or groups[2] or groups[4] or "").strip()
                new_value = (groups[1] or groups[3] or groups[5] or "").strip()
        old = re.search(
            r"(?:旧值|此前的[^，。！？?]{0,80})[^，。！？?]*?为\s*([^，。！？?]+)",
            normalized,
        )
        if old:
            old_value = old.group(1).strip()
    return MemoryIntentResult(
        intent=intent,
        modality=modality,
        source="RULE",
        normalized_text=normalized,
        confidence=1.0
        if intent not in {MemoryIntent.NONE, MemoryIntent.AMBIGUOUS}
        else 0.0,
        fail_closed=intent is MemoryIntent.AMBIGUOUS
        or modality is not Modality.ASSERTED,
        fact_key=fact_key,
        new_value=new_value,
        old_value_optional=old_value,
    )
