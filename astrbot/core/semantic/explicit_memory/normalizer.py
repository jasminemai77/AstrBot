"""Marker-safe normalization for explicit memory semantics."""

from __future__ import annotations

import re
import unicodedata

_MARKERS = re.compile(r"\[(?:MEM|SEM)-[^\]]+\]|\[MSG_ID:[^\]]+\]", re.IGNORECASE)
_COMMAND = re.compile(
    r"^\s*(?:请(?:更新)?记忆|请记住|帮我记住|记住这一点|以后记得)\s*[：:,，]?\s*"
)


def normalize_explicit_memory_text(text: str, *, remove_command: bool = False) -> str:
    """Remove synthetic markers while retaining the user's fact content.

    Args:
        text: Raw user message.
        remove_command: Whether to remove an explicit save/update lead-in.

    Returns:
        Normalized user-visible semantic text.
    """

    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = _MARKERS.sub("", normalized)
    normalized = re.sub(r"已经(?=(?:更改为|改成|更新为))", "", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if remove_command:
        normalized = _COMMAND.sub("", normalized)
    return normalized
