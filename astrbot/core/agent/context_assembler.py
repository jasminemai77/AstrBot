"""Unified context assembler with structured priority ordering."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from enum import IntEnum
from typing import Any


class ContextPriority(IntEnum):
    """Ordered priority tiers for prompt assembly. Lower = higher priority."""

    USER_REQUEST = 0
    REFERENCE_RELATIONS = 1
    WORKING_STATE = 2
    FRESH_EVIDENCE = 3
    RELATED_EVENTS = 4
    PERSON_PROFILE = 5
    RELATIONSHIP_STATE = 6
    GROUP_CONTEXT = 7
    LONG_TERM_MEMORY = 8
    PERSONA_EXPRESSION = 9
    ERROR_DIAGNOSTICS = 10


@dataclass(slots=True)
class ContextItem:
    """One structured context fragment submitted by a module or plugin.

    Modules submit ContextItem instances instead of constructing complete
    prompts. The assembler deduplicates, sorts by priority, and builds
    the final context payload.
    """

    context_id: str = ""
    plugin_id: str = ""
    source: str = ""
    scope: str = "global"
    timestamp: float = 0.0
    confidence: float = 0.5
    freshness: str = "unknown"
    priority: ContextPriority = ContextPriority.LONG_TERM_MEMORY
    content: str = ""
    normalized_hash: str = ""

    def __post_init__(self) -> None:
        if not self.normalized_hash and self.content:
            self.normalized_hash = hashlib.sha256(
                self.content.encode("utf-8", errors="replace")
            ).hexdigest()[:16]
        if not self.context_id:
            self.context_id = f"ctx-{self.normalized_hash}"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["priority"] = int(self.priority)
        return d


class ContextAssembler:
    """Merge, deduplicate, and order context items for prompt construction.

    Design constraints:
    - Modules submit structured ContextItem, never raw prompt strings.
    - Duplicates (same normalized_hash) are merged by keeping the highest
      confidence / freshest timestamp.
    - Error diagnostics (lowest priority) are included only when the
      assembler is explicitly told to retain them.
    - Output is a stable, sorted list ready for prompt serialization.
    """

    MAX_ITEMS_PER_TIER = 8
    MAX_TOTAL_ITEMS = 40

    def __init__(self, *, include_diagnostics: bool = False) -> None:
        self._items: dict[str, ContextItem] = {}
        self.include_diagnostics = include_diagnostics

    def submit(self, item: ContextItem) -> None:
        """Submit one context fragment. Duplicates are merged."""
        if not item.content.strip():
            return
        existing = self._items.get(item.context_id)
        if existing is None:
            self._items[item.context_id] = item
            return
        # Merge: prefer higher confidence, fresher timestamp
        if item.confidence > existing.confidence:
            self._items[item.context_id] = item
        elif item.confidence == existing.confidence:
            if item.timestamp > existing.timestamp:
                self._items[item.context_id] = item

    def assemble(self) -> list[ContextItem]:
        """Return deduplicated items sorted by priority, capped per tier."""
        # Filter out diagnostics unless explicitly included
        items = [
            item for item in self._items.values()
            if self.include_diagnostics
            or item.priority != ContextPriority.ERROR_DIAGNOSTICS
        ]
        items.sort(key=lambda item: (int(item.priority), -item.timestamp))
        # Cap per tier
        result: list[ContextItem] = []
        tier_counts: dict[int, int] = {}
        for item in items:
            tier = int(item.priority)
            count = tier_counts.get(tier, 0)
            if count >= self.MAX_ITEMS_PER_TIER:
                continue
            tier_counts[tier] = count + 1
            result.append(item)
            if len(result) >= self.MAX_TOTAL_ITEMS:
                break
        return result

    def clear(self) -> None:
        """Reset the assembler for a new turn."""
        self._items.clear()
