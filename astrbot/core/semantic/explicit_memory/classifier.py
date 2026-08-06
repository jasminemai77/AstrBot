"""Hybrid rule-first classifier with a structured LLM fallback."""

from __future__ import annotations

from .llm_parser import StructuredMemoryLLMParser
from .models import MemoryIntent, MemoryIntentResult, Modality
from .normalizer import normalize_explicit_memory_text
from .rule_parser import mutation_signal_present, parse_explicit_memory_rule


def is_memory_related(text: str) -> bool:
    """Return whether text should enter explicit-memory semantic parsing."""

    normalized = normalize_explicit_memory_text(text)
    return mutation_signal_present(normalized) or any(
        token in normalized
        for token in (
            "记忆",
            "记住",
            "代号",
            "更改为",
            "改成",
            "更新为",
            "旧值",
            "以新值为准",
        )
    )


def classify_explicit_memory(text: str) -> MemoryIntentResult:
    """Classify high-confidence explicit memory language without a model.

    Args:
        text: Raw message text.

    Returns:
        A deterministic rule result suitable for synchronous route planning.
    """

    return parse_explicit_memory_rule(text)


async def classify_explicit_memory_with_fallback(
    text: str, *, fallback: StructuredMemoryLLMParser | None = None
) -> MemoryIntentResult:
    """Classify explicit memory with rules before any structured LLM fallback.

    Args:
        text: Raw message text.
        fallback: Optional strict JSON parser used only when rules are unresolved.

    Returns:
        A typed semantic result. Missing or failed fallback is fail-closed.
    """

    rule = classify_explicit_memory(text)
    if rule.intent not in {MemoryIntent.NONE, MemoryIntent.AMBIGUOUS}:
        return rule
    if rule.modality is not Modality.ASSERTED:
        return rule
    if fallback is not None and is_memory_related(text):
        return await fallback.parse(text)
    return rule
