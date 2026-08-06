"""Redacted, opt-in diagnostics for the native Gemini search path."""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from astrbot import logger
from astrbot.core.utils.astrbot_path import get_astrbot_root

NATIVE_SEARCH_TRACE_ENV = "ASTRBOT_NATIVE_SEARCH_TRACE"
_TRACE_CONTEXT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "native_search_trace_context", default=None
)


def _hash(value: object) -> str:
    """Return a stable short hash without exposing the source value."""
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def native_search_trace_enabled() -> bool:
    """Return whether detailed native-search diagnostics are enabled."""
    return os.environ.get(NATIVE_SEARCH_TRACE_ENV, "").strip() == "1"


def bind_native_search_trace(event: Any) -> dict[str, Any]:
    """Bind one event's redacted trace identity to the current async context.

    Args:
        event: The AstrBot event carrying the native-search control record.

    Returns:
        The trace context shared by downstream provider calls.
    """
    get_extra = getattr(event, "get_extra", None)
    control = get_extra("native_search_control", {}) if callable(get_extra) else {}
    control = control if isinstance(control, dict) else {}
    existing = get_extra("native_search_trace", {}) if callable(get_extra) else {}
    existing = existing if isinstance(existing, dict) else {}
    trace = {
        "trace_id": str(
            existing.get("trace_id")
            or _hash(f"{control.get('event_hash', '')}|{time.monotonic_ns()}")
        ),
        "event_hash": str(
            control.get("event_hash") or existing.get("event_hash") or "NONE"
        ),
        "route_plan_hash": str(existing.get("route_plan_hash") or "NONE"),
        "canary_decision_hash": str(existing.get("canary_decision_hash") or "NONE"),
        "case_id": str(
            control.get("case_id") or existing.get("case_id") or "native_search"
        ),
        "runtime_instance_hash": str(
            existing.get("runtime_instance_hash") or _runtime_instance_hash()
        ),
        "started_at": float(existing.get("started_at") or time.monotonic()),
    }
    if callable(get_extra):
        plan = get_extra("agent_control_execution_policy", {}) or get_extra(
            "agent_control_shadow_plan", {}
        )
        decision = get_extra("canary_decision", None)
        if trace["route_plan_hash"] == "NONE" and plan:
            trace["route_plan_hash"] = _hash(_safe_json(plan))
        if trace["canary_decision_hash"] == "NONE" and decision is not None:
            trace["canary_decision_hash"] = _hash(repr(decision))
    set_extra = getattr(event, "set_extra", None)
    if callable(set_extra):
        set_extra("native_search_trace", trace)
    _TRACE_CONTEXT.set(trace)
    return trace


def native_search_trace(stage: str, event: Any | None = None, **fields: Any) -> None:
    """Emit one redacted structured trace record when explicitly enabled.

    Args:
        stage: Fixed execution checkpoint name.
        event: Optional event from which trace identity is recovered.
        **fields: Safe scalar diagnostic values; callers must never pass payloads.
    """
    if not native_search_trace_enabled():
        return
    trace = (
        bind_native_search_trace(event) if event is not None else _TRACE_CONTEXT.get()
    )
    trace = trace or {
        "trace_id": _hash(time.monotonic_ns()),
        "event_hash": "NONE",
        "route_plan_hash": "NONE",
        "canary_decision_hash": "NONE",
        "case_id": "native_search",
        "runtime_instance_hash": _runtime_instance_hash(),
        "started_at": time.monotonic(),
    }
    record = {
        "stage": stage,
        "trace_id": trace["trace_id"],
        "event_hash": trace["event_hash"],
        "route_plan_hash": trace["route_plan_hash"],
        "canary_decision_hash": trace["canary_decision_hash"],
        "case_id": trace["case_id"],
        "runtime_instance_hash": trace["runtime_instance_hash"],
        "state": _event_state(event),
        "elapsed_ms": int((time.monotonic() - trace["started_at"]) * 1000),
        **fields,
    }
    line = "[NATIVE_SEARCH_TRACE] " + " ".join(
        f"{key}={_safe_value(value)}" for key, value in record.items()
    )
    logger.info(line)
    try:
        _append_jsonl(record)
    except Exception as exc:  # noqa: BLE001
        print(
            "[NATIVE_SEARCH_TRACE] trace_write_error=true "
            f"exception_type={type(exc).__name__}",
            file=sys.stderr,
            flush=True,
        )


def _append_jsonl(record: dict[str, Any]) -> None:
    """Append one trace record and retain at most three rotated files."""
    path = Path(get_astrbot_root()) / "artifacts" / "native-search-trace.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size >= 5 * 1024 * 1024:
        for index in range(3, 0, -1):
            source = path.with_suffix(f".jsonl.{index}")
            target = path.with_suffix(f".jsonl.{index + 1}")
            if index == 3:
                source.unlink(missing_ok=True)
            elif source.exists():
                source.replace(target)
        path.replace(path.with_suffix(".jsonl.1"))
    with path.open("a", encoding="utf-8", newline="\n") as output:
        output.write(
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        )
        output.flush()


def _event_state(event: Any | None) -> str:
    """Read the current native state without depending on an event implementation."""
    if event is None:
        return "UNKNOWN"
    get_extra = getattr(event, "get_extra", None)
    control = get_extra("native_search_control", {}) if callable(get_extra) else {}
    return (
        str(control.get("state", "UNKNOWN")) if isinstance(control, dict) else "UNKNOWN"
    )


def _runtime_instance_hash() -> str:
    """Return a stable per-process anonymous runtime identifier."""
    return _hash(f"{os.getpid()}|{os.environ.get('ASTRBOT_ROOT', '')}")


def _safe_json(value: Any) -> str:
    """Serialize route metadata for hashing only."""
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(value)


def _safe_value(value: Any) -> str:
    """Render fixed diagnostic values as one log-token-safe scalar."""
    if value is None:
        return "NONE"
    if isinstance(value, bool):
        return str(value).lower()
    return str(value).replace("\r", "_").replace("\n", "_").replace(" ", "_")
