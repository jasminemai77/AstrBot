"""Deterministic policy mapping memory semantics to canonical tools."""

from __future__ import annotations

from dataclasses import dataclass

from .models import MemoryIntent, MemoryIntentResult, Modality


@dataclass(frozen=True, slots=True)
class MemoryToolPolicy:
    """Non-executing policy decision for an explicit-memory request."""

    selected_tool: str = ""
    required: bool = False
    fail_closed: bool = False
    action: str = "NO_WRITE"


def decide_memory_tool(result: MemoryIntentResult) -> MemoryToolPolicy:
    """Map one classified result to a canonical no-write/save/search policy.

    Args:
        result: Typed semantic classification.

    Returns:
        A policy that the Router may authorize and the Runner may verify.
    """

    if result.modality is not Modality.ASSERTED:
        return MemoryToolPolicy(fail_closed=result.fail_closed, action="NO_WRITE")
    if result.intent in {MemoryIntent.CREATE_FACT, MemoryIntent.UPDATE_FACT}:
        return MemoryToolPolicy("save_memory", True, False, "SAVE_MEMORY")
    if result.intent in {MemoryIntent.QUERY_CURRENT_FACT, MemoryIntent.QUERY_HISTORY}:
        return MemoryToolPolicy("search_memory", True, False, "SEARCH_MEMORY")
    if result.intent is MemoryIntent.AMBIGUOUS:
        return MemoryToolPolicy(fail_closed=True, action="ASK_CONFIRMATION")
    return MemoryToolPolicy(action="NO_WRITE")
