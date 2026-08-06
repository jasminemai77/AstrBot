"""Immutable route contracts shared by the router and execution consumers."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Any

from .model_tier_policy import LLMCallRole, validate_llm_call_role

ROUTE_EXECUTION_PLAN_EXTRA_KEY = "route_execution_plan"
ROUTE_EXECUTION_PLAN_SCHEMA_VERSION = 1
_COVERED_ROUTE_KINDS = {"TEXT", "CAPABILITY_QUERY", "NATIVE_SEARCH"}


class RoutePlanState(StrEnum):
    """Monotonic lifecycle states for an event-bound route plan."""

    CREATED = "CREATED"
    COMMITTED = "COMMITTED"
    CONSUMED = "CONSUMED"


ROUTE_PLAN_STATE_EXTRA_KEY = "route_execution_plan_state"


def provider_protocol(provider_id: str) -> str:
    """Return the stable protocol label for a planned provider.

    Args:
        provider_id: Configured provider identifier.

    Returns:
        A trace-safe protocol label used for plan validation.
    """

    if provider_id.startswith("apinebula_gemini_native_search/"):
        return "GEMINI_NATIVE"
    if provider_id.startswith("apinebula_gemini/"):
        return "OPENAI_COMPAT"
    return "CONFIGURED"


@dataclass(frozen=True, slots=True)
class RouteExecutionPlan:
    """Single immutable execution authority for one scoped routed event."""

    plan_id: str
    intent_id: str
    route_kind: str
    selected_tier: str
    selected_provider_id: str
    provider_protocol: str
    execution_mode: str
    required_tool_name: str = ""
    required_tool_mandatory: bool = False
    tool_execution_authority: str = "FUNCTION_TOOL_MANAGER"
    reply_provider_id: str = ""
    reply_provider_protocol: str = ""
    provider_selection_locked: bool = True
    fallback_policy: str = "NONE"
    fallback_provider_ids: tuple[str, ...] = ()
    native_search_allowed: bool = False
    standard_pipeline_allowed: bool = True
    decision_generation: int = 1
    committed_at: int = 0
    committed_by: str = "semantic_router"
    plan_schema_version: int = ROUTE_EXECUTION_PLAN_SCHEMA_VERSION
    required_tool_arguments: tuple[tuple[str, str], ...] = ()
    lifecycle_state: RoutePlanState = RoutePlanState.COMMITTED
    plan_fingerprint: str = field(default="", compare=True)

    @classmethod
    def create(cls, **values: Any) -> RouteExecutionPlan:
        """Create a plan with a stable canonical fingerprint.

        Args:
            **values: Validated plan fields excluding generated identity values.

        Returns:
            Frozen and fingerprinted plan instance.
        """

        values.setdefault("plan_id", uuid.uuid4().hex)
        values.setdefault("committed_at", int(time.time()))
        values.setdefault("reply_provider_id", values.get("selected_provider_id", ""))
        values.setdefault(
            "reply_provider_protocol",
            values.get("provider_protocol", "CONFIGURED"),
        )
        provisional = cls(**values)
        return cls(
            **{**asdict(provisional), "plan_fingerprint": provisional.fingerprint()}
        )

    def fingerprint(self) -> str:
        """Hash canonical public plan data without retaining runtime objects."""

        data = asdict(self)
        data.pop("plan_fingerprint", None)
        return hashlib.sha256(
            json.dumps(
                data, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()

    def is_valid(self) -> bool:
        """Return whether the immutable contents still match its committed hash."""

        return (
            bool(self.plan_fingerprint) and self.plan_fingerprint == self.fingerprint()
        )

    def transition(self, target: RoutePlanState) -> RouteExecutionPlan:
        """Return the next immutable lifecycle state or reject an invalid transition.

        Args:
            target: Requested successor state.

        Returns:
            A re-fingerprinted immutable successor.

        Raises:
            ValueError: If the transition is not strictly monotonic.
        """

        allowed = {
            RoutePlanState.CREATED: RoutePlanState.COMMITTED,
            RoutePlanState.COMMITTED: RoutePlanState.CONSUMED,
        }
        if allowed.get(self.lifecycle_state) is not target:
            raise ValueError(
                f"ROUTE_PLAN_INVALID_TRANSITION:{self.lifecycle_state}->{target}"
            )
        provisional = replace(self, lifecycle_state=target, plan_fingerprint="")
        return replace(provisional, plan_fingerprint=provisional.fingerprint())

    def tool_arguments(self) -> dict[str, str]:
        """Return a detached copy of the committed required-tool arguments."""

        return dict(self.required_tool_arguments)

    def projection(self) -> dict[str, Any]:
        """Return the only mutable transport projection allowed downstream."""

        return {
            "route_plan_reference": self.plan_id,
            "route_plan_fingerprint": self.plan_fingerprint,
            "route_plan_schema_version": self.plan_schema_version,
            "route_kind": self.route_kind,
            "provider_selection_locked": self.provider_selection_locked,
            "fallback_policy": self.fallback_policy,
            "required_tool_name": self.required_tool_name,
            "required_tool_mandatory": self.required_tool_mandatory,
            "execution_mode": self.execution_mode,
            "route_plan_state": self.lifecycle_state.value,
        }


def get_route_execution_plan(event: Any) -> tuple[RouteExecutionPlan | None, str]:
    """Read the one event-bound plan and verify its lifecycle projection.

    The event extra is the authoritative storage location.  The state extra is
    intentionally only an observable projection, but, once present, it must
    agree with the frozen plan rather than becoming a competing state source.

    Args:
        event: Event that may carry a route execution plan.

    Returns:
        The verified plan and an empty reason, or ``None`` and a stable reason.
    """

    if event is None or not hasattr(event, "get_extra"):
        return None, "ROUTE_PLAN_NOT_COMMITTED"
    plan = event.get_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, None)
    if plan is None:
        return None, "ROUTE_PLAN_NOT_COMMITTED"
    if not isinstance(plan, RouteExecutionPlan) or not plan.is_valid():
        return None, "ROUTE_PLAN_MUTATION_DETECTED"
    projected_state = event.get_extra(ROUTE_PLAN_STATE_EXTRA_KEY, None)
    if projected_state is not None and projected_state != plan.lifecycle_state.value:
        return None, "ROUTE_PLAN_MUTATION_DETECTED"
    return plan, ""


def commit_route_execution_plan(
    event: Any, plan: RouteExecutionPlan
) -> tuple[bool, str]:
    """Atomically attach the single committed plan allowed for an event.

    Args:
        event: Event that owns the route-decision lifecycle.
        plan: Newly created or already committed immutable plan.

    Returns:
        ``(True, plan_id)`` on success or a stable rejection code.
    """

    existing = event.get_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, None)
    if existing is not None:
        existing_plan, reason = get_route_execution_plan(event)
        if existing_plan is None:
            return False, reason
        if existing_plan.plan_id == plan.plan_id and (
            existing_plan.plan_fingerprint == plan.plan_fingerprint
        ):
            return True, "ROUTE_PLAN_REUSED"
        return False, "ROUTE_PLAN_DUPLICATE_COMMIT"
    if not plan.is_valid():
        return False, "ROUTE_PLAN_MUTATION_DETECTED"
    if plan.lifecycle_state is RoutePlanState.CREATED:
        plan = plan.transition(RoutePlanState.COMMITTED)
    if plan.lifecycle_state is not RoutePlanState.COMMITTED:
        return False, "ROUTE_PLAN_INVALID_STATE"
    event.set_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, plan)
    event.set_extra(ROUTE_PLAN_STATE_EXTRA_KEY, plan.lifecycle_state.value)
    return True, plan.plan_id


def consume_route_execution_plan(event: Any) -> tuple[bool, str]:
    """Mark the committed plan consumed exactly once before delivery.

    Args:
        event: Event owning the committed route plan.

    Returns:
        ``(True, plan_id)`` or a stable lifecycle rejection code.
    """

    plan, reason = get_route_execution_plan(event)
    if plan is None:
        return False, reason
    if plan.lifecycle_state is RoutePlanState.CONSUMED:
        return True, "ROUTE_PLAN_REUSED"
    if plan.lifecycle_state is not RoutePlanState.COMMITTED:
        return False, "ROUTE_PLAN_INVALID_STATE"
    consumed = plan.transition(RoutePlanState.CONSUMED)
    event.set_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, consumed)
    event.set_extra(ROUTE_PLAN_STATE_EXTRA_KEY, consumed.lifecycle_state.value)
    policy = event.get_extra("agent_execution_policy", None)
    if isinstance(policy, dict):
        policy = {**policy, **consumed.projection()}
        event.set_extra("agent_execution_policy", policy)
    return True, consumed.plan_id


def terminate_route_execution_plan(event: Any) -> tuple[bool, str]:
    """Compatibility acknowledgement without creating a plan terminal state.

    Event terminality belongs to the delivery authority. This legacy helper now
    only records that route execution completed after ``CONSUMED`` so older
    callers can migrate without reintroducing ``ROUTE_PLAN_TERMINAL``.
    """

    plan, reason = get_route_execution_plan(event)
    if plan is None:
        return False, reason
    if plan.lifecycle_state is not RoutePlanState.CONSUMED:
        return False, "ROUTE_PLAN_INVALID_STATE"
    if event.get_extra("route_execution_completed", False):
        return True, "ROUTE_PLAN_REUSED"
    event.set_extra("route_execution_completed", True)
    return True, plan.plan_id


@dataclass(frozen=True, slots=True)
class CanonicalIntentFrame:
    """Detached semantic authority created before route or provider selection."""

    intent_id: str
    primary_intent: str
    action_intent: str
    target_object: str
    domain_scope: str
    freshness_requirement: bool
    external_source_requirement: bool
    explicit_source: str
    capability_operation: str = ""
    required_capability: str = ""
    required_tool_name: str = ""
    positive_evidence: tuple[str, ...] = ()
    negative_evidence: tuple[str, ...] = ()
    veto_reasons: tuple[str, ...] = ()
    subtasks: tuple[str, ...] = ()
    confidence: float = 0.0
    resolution_source: str = "DETERMINISTIC"
    resolver_version: str = "canonical-v1"

    @property
    def native_search_vetoed(self) -> bool:
        """Return whether internal scope evidence excludes external search."""

        return bool(self.veto_reasons)


def validate_route_execution_plan(
    event: Any,
    *,
    actual_provider_id: str = "",
    actual_protocol: str = "",
    actual_tool_name: str = "",
    primary_reply: bool = False,
    call_role: LLMCallRole | str | None = None,
) -> tuple[bool, str]:
    """Validate a committed plan before an irreversible execution step.

    Args:
        event: Event carrying the committed plan and policy projection.
        actual_provider_id: Provider about to receive a request.
        actual_protocol: Provider protocol about to receive a request.
        actual_tool_name: Tool about to execute.
        primary_reply: Whether a user-facing reply model call is about to start.

    Returns:
        ``(True, "")`` when execution may continue, otherwise a stable error code.
    """

    plan, reason = get_route_execution_plan(event)
    if plan is None and reason == "ROUTE_PLAN_NOT_COMMITTED":
        return True, ""
    if plan is None:
        return False, reason
    if (
        not plan.provider_selection_locked
        or plan.route_kind not in _COVERED_ROUTE_KINDS
    ):
        return True, ""
    policy = event.get_extra("agent_execution_policy", {})
    projection = plan.projection()
    if (
        not isinstance(policy, dict)
        or any(policy.get(field) != expected for field, expected in projection.items())
        or policy.get("provider_id") != plan.selected_provider_id
    ):
        return False, "ROUTE_PLAN_MUTATION_DETECTED"
    if plan.lifecycle_state not in {RoutePlanState.COMMITTED, RoutePlanState.CONSUMED}:
        return False, "ROUTE_PLAN_INVALID_STATE"
    effective_role = call_role or (
        LLMCallRole.PRIMARY_REPLY if primary_reply else LLMCallRole.LEGACY_UNCLASSIFIED
    )
    role_valid, role_reason = validate_llm_call_role(
        effective_role,
        committed_plan=bool(actual_provider_id),
        primary_reply=primary_reply,
    )
    if not role_valid:
        return False, role_reason
    role = LLMCallRole(effective_role)
    if actual_tool_name and plan.required_tool_mandatory:
        if actual_tool_name != plan.required_tool_name:
            return False, "ROUTE_PLAN_EXECUTION_MISMATCH"
    if actual_provider_id:
        expected_provider = plan.reply_provider_id or plan.selected_provider_id
        if actual_provider_id != expected_provider or (
            actual_protocol and actual_protocol != plan.reply_provider_protocol
        ):
            return False, "ROUTE_PLAN_EXECUTION_MISMATCH"
    if (
        (primary_reply or role is LLMCallRole.PRIMARY_REPLY)
        and plan.required_tool_mandatory
        and not event.get_extra("route_plan_required_tool_completed", False)
    ):
        return False, "ROUTE_PLAN_REQUIRED_TOOL_INCOMPLETE"
    return True, ""
