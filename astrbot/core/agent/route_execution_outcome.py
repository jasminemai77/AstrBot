"""Immutable execution outcomes that precede presentation and delivery.

This module deliberately does not own event terminality or delivery state.  A
route outcome describes what execution produced; the existing presentation and
delivery authorities decide how, when, and whether that result is delivered.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

ROUTE_EXECUTION_OUTCOME_EXTRA_KEY = "route_execution_outcome"


class RouteExecutionStatus(StrEnum):
    """The terminal status of route execution, before event delivery."""

    SUCCESS = "SUCCESS"
    CONTROLLED_FAILURE = "CONTROLLED_FAILURE"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class RouteExecutionResultKind(StrEnum):
    """The kind of value made available to presentation."""

    NONE = "NONE"
    TOOL_RESULT = "TOOL_RESULT"
    PROVIDER_RESPONSE = "PROVIDER_RESPONSE"
    PRESENTATION_RESULT = "PRESENTATION_RESULT"
    FAILURE = "FAILURE"


@dataclass(frozen=True, slots=True)
class RouteExecutionOutcome:
    """One immutable result of executing a consumed route plan.

    Result fields intentionally hold opaque references.  Their producers own
    their concrete result types, while this contract owns the status and the
    correlation data needed by presentation, bundle creation, and delivery.
    It never represents an event terminal state.

    Args:
        plan_id: Committed route plan identity.
        plan_fingerprint: Fingerprint of the consumed route plan.
        intent_id: Canonical intent identity associated with the plan.
        decision_generation: Generation of the routing decision.
        execution_status: Final status of route execution.
        result_kind: Category of result supplied to presentation.
        required_tool_name: Required tool selected by the plan, if any.
        required_tool_completed: Whether the required tool completed.
        required_tool_result: Opaque result returned by the required tool.
        provider_call_completed: Whether a provider call completed.
        provider_response: Opaque response returned by the provider.
        presentation_result: Optional presentation produced from this outcome.
        failure_code: Stable machine-readable failure or rejection code.
        failure_message: User-safe, controlled failure detail.
        user_visible_reply_required: Whether presentation must make a reply.
        delivery_required: Whether the normal delivery path must run.
    """

    plan_id: str
    plan_fingerprint: str
    intent_id: str
    decision_generation: int
    execution_status: RouteExecutionStatus
    result_kind: RouteExecutionResultKind
    required_tool_name: str = ""
    required_tool_completed: bool = False
    required_tool_result: Any = None
    provider_call_completed: bool = False
    provider_response: Any = None
    presentation_result: Any = None
    failure_code: str = ""
    failure_message: str = ""
    user_visible_reply_required: bool = True
    delivery_required: bool = True

    def __post_init__(self) -> None:
        """Reject incomplete correlation and contradictory status data."""

        if not self.plan_id or not self.plan_fingerprint or not self.intent_id:
            raise ValueError("ROUTE_EXECUTION_OUTCOME_MISSING_CORRELATION")
        if self.decision_generation < 1:
            raise ValueError("ROUTE_EXECUTION_OUTCOME_INVALID_GENERATION")
        if self.required_tool_completed and not self.required_tool_name:
            raise ValueError("ROUTE_EXECUTION_OUTCOME_TOOL_NAME_REQUIRED")
        if self.execution_status is RouteExecutionStatus.SUCCESS:
            if self.failure_code or self.failure_message:
                raise ValueError("ROUTE_EXECUTION_OUTCOME_SUCCESS_HAS_FAILURE")
        elif not self.failure_code:
            raise ValueError("ROUTE_EXECUTION_OUTCOME_FAILURE_CODE_REQUIRED")

    @classmethod
    def success(
        cls,
        plan: Any,
        *,
        result_kind: RouteExecutionResultKind = RouteExecutionResultKind.PROVIDER_RESPONSE,
        required_tool_name: str = "",
        required_tool_completed: bool = False,
        required_tool_result: Any = None,
        provider_call_completed: bool = False,
        provider_response: Any = None,
        presentation_result: Any = None,
        user_visible_reply_required: bool = True,
        delivery_required: bool = True,
    ) -> RouteExecutionOutcome:
        """Build a successful outcome correlated to a committed plan.

        Args:
            plan: Plan-like object with immutable correlation fields.
            result_kind: Category of the produced result.
            required_tool_name: Required tool that produced the optional result.
            required_tool_completed: Whether a required tool completed.
            required_tool_result: Opaque required-tool result.
            provider_call_completed: Whether the reply provider completed.
            provider_response: Opaque provider response.
            presentation_result: Optional presentation created from the result.
            user_visible_reply_required: Whether normal presentation is needed.
            delivery_required: Whether normal delivery is needed.

        Returns:
            Frozen successful execution outcome.
        """

        return cls._from_plan(
            plan,
            execution_status=RouteExecutionStatus.SUCCESS,
            result_kind=result_kind,
            required_tool_name=required_tool_name
            or getattr(plan, "required_tool_name", ""),
            required_tool_completed=required_tool_completed,
            required_tool_result=required_tool_result,
            provider_call_completed=provider_call_completed,
            provider_response=provider_response,
            presentation_result=presentation_result,
            user_visible_reply_required=user_visible_reply_required,
            delivery_required=delivery_required,
        )

    @classmethod
    def controlled_failure(
        cls,
        plan: Any,
        *,
        failure_code: str,
        failure_message: str,
        required_tool_name: str = "",
        required_tool_completed: bool = False,
        required_tool_result: Any = None,
        provider_call_completed: bool = False,
        provider_response: Any = None,
    ) -> RouteExecutionOutcome:
        """Build a user-presentable failure that still follows delivery.

        Args:
            plan: Plan-like object with immutable correlation fields.
            failure_code: Stable failure classification.
            failure_message: Controlled user-safe explanation.
            required_tool_name: Required tool that failed, if applicable.
            required_tool_completed: Whether the required tool completed first.
            required_tool_result: Opaque result from a failed tool execution.
            provider_call_completed: Whether a provider call completed.
            provider_response: Opaque provider response when it failed.

        Returns:
            Frozen controlled-failure outcome.
        """

        return cls._from_plan(
            plan,
            execution_status=RouteExecutionStatus.CONTROLLED_FAILURE,
            result_kind=RouteExecutionResultKind.FAILURE,
            failure_code=failure_code,
            failure_message=failure_message,
            required_tool_name=required_tool_name
            or getattr(plan, "required_tool_name", ""),
            required_tool_completed=required_tool_completed,
            required_tool_result=required_tool_result,
            provider_call_completed=provider_call_completed,
            provider_response=provider_response,
        )

    @classmethod
    def rejected(
        cls,
        plan: Any,
        *,
        failure_code: str,
        failure_message: str,
        delivery_required: bool = True,
    ) -> RouteExecutionOutcome:
        """Build a no-subtask rejection with an optional normal delivery.

        Args:
            plan: Plan-like object with immutable correlation fields.
            failure_code: Stable rejection classification.
            failure_message: Controlled user-safe explanation.
            delivery_required: Whether normal delivery should present the reply.

        Returns:
            Frozen rejected execution outcome.
        """

        return cls._from_plan(
            plan,
            execution_status=RouteExecutionStatus.REJECTED,
            result_kind=RouteExecutionResultKind.FAILURE,
            failure_code=failure_code,
            failure_message=failure_message,
            user_visible_reply_required=delivery_required,
            delivery_required=delivery_required,
        )

    @classmethod
    def _from_plan(cls, plan: Any, **values: Any) -> RouteExecutionOutcome:
        """Copy only required immutable correlation values from a plan.

        Args:
            plan: Plan-like object carrying correlation attributes.
            **values: Outcome-specific field values.

        Returns:
            Frozen outcome bound to the supplied plan.
        """

        return cls(
            plan_id=plan.plan_id,
            plan_fingerprint=plan.plan_fingerprint,
            intent_id=plan.intent_id,
            decision_generation=plan.decision_generation,
            **values,
        )

    def correlation_metadata(self) -> dict[str, str | int]:
        """Return trace metadata safe to propagate outside user-visible content.

        Returns:
            Detached delivery metadata containing only correlation and status.
        """

        return {
            "plan_id": self.plan_id,
            "plan_fingerprint": self.plan_fingerprint,
            "intent_id": self.intent_id,
            "decision_generation": self.decision_generation,
            "execution_status": self.execution_status.value,
            "result_kind": self.result_kind.value,
        }


def attach_route_execution_outcome(event: Any, outcome: RouteExecutionOutcome) -> None:
    """Attach one frozen outcome for downstream presentation consumers.

    Args:
        event: Event exposing ``set_extra`` for transient transport metadata.
        outcome: Frozen execution result to attach.

    Raises:
        ValueError: If an incompatible outcome has already been attached.
    """

    existing = event.get_extra(ROUTE_EXECUTION_OUTCOME_EXTRA_KEY, None)
    if existing is not None and existing != outcome:
        raise ValueError("ROUTE_EXECUTION_OUTCOME_DUPLICATE")
    event.set_extra(ROUTE_EXECUTION_OUTCOME_EXTRA_KEY, outcome)


def get_route_execution_outcome(event: Any) -> RouteExecutionOutcome | None:
    """Read a typed outcome without assigning event or delivery state.

    Args:
        event: Event that may carry an outcome.

    Returns:
        The immutable outcome, or ``None`` when no valid outcome is attached.
    """

    outcome = event.get_extra(ROUTE_EXECUTION_OUTCOME_EXTRA_KEY, None)
    return outcome if isinstance(outcome, RouteExecutionOutcome) else None
