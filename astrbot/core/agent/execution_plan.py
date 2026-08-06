"""Structured execution plan produced by the Agent Control Plane."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class ExecutionPlan:
    """A validated execution contract produced by semantic planning.

    The plan is the bridge between policy decisions and the unified executor.
    When ``tool_required=True`` and the plan exists, the executor MUST produce
    at least one ``ExecutionAttempt``; otherwise the run is ``FAILED`` with
    ``PLAN_NOT_EXECUTED``.
    """

    run_id: str = ""
    intent: str = "chat"
    capability_id: str = ""
    selected_tool: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    fallback_tools: list[str] = field(default_factory=list)
    required_evidence: list[str] = field(default_factory=list)
    completion_check: dict[str, Any] = field(default_factory=dict)
    risk_level: str = "R3"
    timeout_seconds: float = 120.0
    max_attempts: int = 1
    allow_parameter_repair: bool = True
    allow_fallback: bool = True
    requires_confirmation: bool = False
    direct_execution_allowed: bool = False

    def is_required(self) -> bool:
        """Return True when the plan mandates at least one tool execution."""
        return bool(self.capability_id or self.selected_tool)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible representation for audit trails."""
        return asdict(self)


# Error type for plan-not-executed failures
PLAN_NOT_EXECUTED = "PLAN_NOT_EXECUTED"
