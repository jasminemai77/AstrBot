"""Hybrid, fail-closed semantics for explicit memory requests."""

from .classifier import (
    classify_explicit_memory,
    classify_explicit_memory_with_fallback,
    is_memory_related,
)
from .models import MemoryIntent, MemoryIntentResult, Modality
from .policy import MemoryToolPolicy, decide_memory_tool
from .rule_parser import mutation_signal_present

__all__ = [
    "MemoryIntent",
    "MemoryIntentResult",
    "MemoryToolPolicy",
    "Modality",
    "classify_explicit_memory",
    "classify_explicit_memory_with_fallback",
    "decide_memory_tool",
    "is_memory_related",
    "mutation_signal_present",
]
