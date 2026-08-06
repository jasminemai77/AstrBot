"""Typed contracts for explicit-memory semantic classification."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any


class MemoryIntent(StrEnum):
    """Intent types supported by the explicit-memory policy."""

    CREATE_FACT = "CREATE_FACT"
    UPDATE_FACT = "UPDATE_FACT"
    QUERY_CURRENT_FACT = "QUERY_CURRENT_FACT"
    QUERY_HISTORY = "QUERY_HISTORY"
    DELETE_FACT = "DELETE_FACT"
    ADD_ALIAS = "ADD_ALIAS"
    AMBIGUOUS = "AMBIGUOUS"
    NONE = "NONE"


class Modality(StrEnum):
    """Whether a statement is safe to treat as an asserted user request."""

    ASSERTED = "ASSERTED"
    NEGATED = "NEGATED"
    HYPOTHETICAL = "HYPOTHETICAL"
    CONDITIONAL = "CONDITIONAL"
    UNCERTAIN = "UNCERTAIN"
    QUOTED = "QUOTED"


@dataclass(frozen=True, slots=True)
class MemoryIntentResult:
    """A bounded semantic result that cannot execute a tool itself.

    Args:
        intent: Classified explicit-memory intent.
        modality: Safety-relevant statement modality.
        source: ``RULE`` or ``LLM`` classification source.
        normalized_text: Marker-free user statement for later argument building.
        confidence: Bounded confidence for diagnostics only.
        fail_closed: Whether uncertain parsing must deny mutation.
    """

    intent: MemoryIntent
    modality: Modality
    source: str
    normalized_text: str
    confidence: float
    fail_closed: bool = False
    fact_key: str = ""
    new_value: str = ""
    old_value_optional: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-safe event-extra value."""

        return asdict(self)

    @classmethod
    def from_value(cls, value: object) -> MemoryIntentResult | None:
        """Validate an event-extra semantic result.

        Args:
            value: JSON-like semantic result from the Router.

        Returns:
            A typed result, or ``None`` when the value is invalid.
        """

        if not isinstance(value, dict):
            return None
        try:
            confidence = float(value.get("confidence", 0.0))
            if not 0.0 <= confidence <= 1.0:
                return None
            return cls(
                intent=MemoryIntent(str(value.get("intent", ""))),
                modality=Modality(str(value.get("modality", ""))),
                source=str(value.get("source", "")),
                normalized_text=str(value.get("normalized_text", "")),
                confidence=confidence,
                fail_closed=bool(value.get("fail_closed", False)),
                fact_key=str(value.get("fact_key", "")),
                new_value=str(value.get("new_value", "")),
                old_value_optional=str(value.get("old_value_optional", "")),
            )
        except (TypeError, ValueError):
            return None
