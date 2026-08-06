"""Strict structured fallback parser for unresolved memory language."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any

from .models import MemoryIntent, MemoryIntentResult, Modality
from .normalizer import normalize_explicit_memory_text

StructuredLLMCall = Callable[[str], Awaitable[str]]


class StructuredMemoryLLMParser:
    """Validate a narrow JSON-only LLM fallback result."""

    def __init__(self, call: StructuredLLMCall) -> None:
        self._call = call

    async def parse(self, text: str) -> MemoryIntentResult:
        """Parse unresolved text, failing closed on timeout or invalid JSON.

        Args:
            text: Normalized user input to classify.

        Returns:
            A validated LLM result or fail-closed ambiguity.
        """

        normalized = normalize_explicit_memory_text(text)
        try:
            raw = await self._call(normalized)
            match = re.search(r"\{.*\}", raw, flags=re.S)
            data: Any = json.loads(match.group(0)) if match else None
            if not isinstance(data, dict):
                raise ValueError("memory intent result must be an object")
            intent = MemoryIntent(str(data.get("intent", "")))
            modality = Modality(str(data.get("modality", "")))
            confidence = float(data.get("confidence", 0.0))
            if not 0.0 <= confidence <= 1.0:
                raise ValueError("confidence outside range")
            return MemoryIntentResult(
                intent=intent,
                modality=modality,
                source="LLM",
                normalized_text=normalized,
                confidence=confidence,
                fail_closed=bool(data.get("fail_closed", False)),
                fact_key=str(data.get("fact_key", "")),
                new_value=str(data.get("new_value", "")),
                old_value_optional=str(data.get("old_value_optional", "")),
            )
        except Exception:
            return MemoryIntentResult(
                intent=MemoryIntent.AMBIGUOUS,
                modality=Modality.UNCERTAIN,
                source="LLM",
                normalized_text=normalized,
                confidence=0.0,
                fail_closed=True,
            )
