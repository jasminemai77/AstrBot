"""Opt-in, redacted diagnostics for deterministic memory tool execution."""

from __future__ import annotations

import hashlib
import os
import uuid
from typing import Any

from astrbot import logger

TRACE_ENV = "ASTRBOT_MEMORY_PIPELINE_TRACE"
TRACE_ID_KEY = "memory_pipeline_trace_id"
TRACE_COUNTS_KEY = "memory_pipeline_trace_counts"


def enabled() -> bool:
    """Return whether temporary memory pipeline tracing is enabled."""

    return os.environ.get(TRACE_ENV) == "1"


def start(event: Any) -> str | None:
    """Create the one redacted trace identifier for a deterministic request.

    Args:
        event: Event that owns the deterministic memory request.

    Returns:
        The trace identifier when tracing is enabled, otherwise ``None``.
    """

    if not enabled() or event is None or not hasattr(event, "set_extra"):
        return None
    current = event.get_extra(TRACE_ID_KEY, None) if hasattr(event, "get_extra") else None
    if current:
        return str(current)
    trace_id = uuid.uuid4().hex[:16]
    event.set_extra(TRACE_ID_KEY, trace_id)
    event.set_extra(TRACE_COUNTS_KEY, {})
    record(event, "TRACE_STARTED")
    return trace_id


def object_hash(event: Any, value: Any) -> str:
    """Return a trace-scoped object identity hash without exposing an address.

    Args:
        event: Event containing the trace identifier.
        value: Object whose process-local identity must be compared.

    Returns:
        A short trace-scoped hash, or ``MISSING`` for no object.
    """

    if value is None:
        return "MISSING"
    trace_id = (
        str(event.get_extra(TRACE_ID_KEY, "") or "")
        if event is not None and hasattr(event, "get_extra")
        else ""
    )
    if not trace_id:
        return "DISABLED"
    return hashlib.sha256(f"{trace_id}:{id(value)}".encode()).hexdigest()[:16]


def record(event: Any, stage: str, /, **fields: Any) -> None:
    """Write one redacted trace event and optionally increment a stage counter.

    Args:
        event: Event holding the active trace state.
        stage: Fixed pipeline stage name.
        **fields: Only booleans, integers, type names, and redacted hashes.
    """

    if not enabled() or event is None or not hasattr(event, "get_extra"):
        return
    trace_id = str(event.get_extra(TRACE_ID_KEY, "") or "")
    if not trace_id:
        return
    increment = fields.pop("_increment", None)
    if increment and hasattr(event, "set_extra"):
        counts = event.get_extra(TRACE_COUNTS_KEY, {})
        counts = dict(counts) if isinstance(counts, dict) else {}
        key = str(increment)
        counts[key] = int(counts.get(key, 0) or 0) + 1
        event.set_extra(TRACE_COUNTS_KEY, counts)
    safe_fields = {
        key: value
        for key, value in fields.items()
        if isinstance(value, (bool, int, float))
        or (isinstance(value, str) and len(value) <= 128)
    }
    payload = " ".join(
        f"{key}={safe_fields[key]}" for key in sorted(safe_fields)
    )
    logger.info(
        "memory_pipeline_trace trace_id=%s stage=%s%s",
        trace_id,
        stage,
        f" {payload}" if payload else "",
    )


def counts(event: Any) -> dict[str, int]:
    """Return a sanitized copy of the active trace counters.

    Args:
        event: Event holding the active trace state.

    Returns:
        Counter values for the current trace, or an empty mapping.
    """

    if not enabled() or event is None or not hasattr(event, "get_extra"):
        return {}
    raw_counts = event.get_extra(TRACE_COUNTS_KEY, {})
    if not isinstance(raw_counts, dict):
        return {}
    return {str(key): int(value or 0) for key, value in raw_counts.items()}
