"""Independent contracts for immutable route execution outcomes."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from astrbot.core.agent.route_execution_outcome import (
    ROUTE_EXECUTION_OUTCOME_EXTRA_KEY,
    RouteExecutionOutcome,
    RouteExecutionResultKind,
    RouteExecutionStatus,
    attach_route_execution_outcome,
    get_route_execution_outcome,
)


@pytest.fixture
def plan() -> SimpleNamespace:
    """Provide the correlation contract expected from a consumed plan."""

    return SimpleNamespace(
        plan_id="plan-1",
        plan_fingerprint="fingerprint-1",
        intent_id="intent-1",
        decision_generation=3,
    )


class _Event:
    """Minimal event metadata store; it deliberately has no terminal state."""

    def __init__(self) -> None:
        self.extras: dict[str, object] = {}

    def get_extra(self, key: str, default: object = None) -> object:
        """Read a stored value.

        Args:
            key: Metadata key.
            default: Fallback when the key is absent.

        Returns:
            Stored value or fallback.
        """

        return self.extras.get(key, default)

    def set_extra(self, key: str, value: object) -> None:
        """Store metadata without affecting delivery or terminality.

        Args:
            key: Metadata key.
            value: Value to store.
        """

        self.extras[key] = value


def test_success_carries_plan_correlation_and_execution_results(plan) -> None:
    """Successful capability execution retains tool/provider result references."""

    outcome = RouteExecutionOutcome.success(
        plan,
        required_tool_name="search_capabilities",
        required_tool_completed=True,
        required_tool_result={"capabilities": ["office"]},
        provider_call_completed=True,
        provider_response="formatted capabilities",
    )

    assert outcome.execution_status is RouteExecutionStatus.SUCCESS
    assert outcome.result_kind is RouteExecutionResultKind.PROVIDER_RESPONSE
    assert outcome.plan_id == "plan-1"
    assert outcome.intent_id == "intent-1"
    assert outcome.required_tool_completed
    assert outcome.provider_call_completed
    assert outcome.failure_code == ""


def test_success_can_represent_a_presentation_without_delivery_state(plan) -> None:
    """Presentation is an optional result reference, not an event terminal."""

    presentation = object()
    outcome = RouteExecutionOutcome.success(
        plan,
        result_kind=RouteExecutionResultKind.PRESENTATION_RESULT,
        presentation_result=presentation,
    )

    assert outcome.presentation_result is presentation
    assert outcome.delivery_required
    assert not hasattr(outcome, "terminal_state")
    assert not hasattr(outcome, "delivery_committed")


def test_controlled_failure_requires_normal_user_visible_delivery(plan) -> None:
    """Tool unavailability becomes a controlled presentation input."""

    outcome = RouteExecutionOutcome.controlled_failure(
        plan,
        failure_code="CAPABILITY_TOOL_UNAVAILABLE",
        failure_message="The capability query tool is temporarily unavailable.",
    )

    assert outcome.execution_status is RouteExecutionStatus.CONTROLLED_FAILURE
    assert outcome.result_kind is RouteExecutionResultKind.FAILURE
    assert outcome.user_visible_reply_required
    assert outcome.delivery_required
    assert not outcome.provider_call_completed


def test_rejection_represents_zero_subtask_execution(plan) -> None:
    """Mixed-intent rejection makes no tool or provider completion claim."""

    outcome = RouteExecutionOutcome.rejected(
        plan,
        failure_code="MIXED_ROUTE_UNSUPPORTED",
        failure_message="Please split the request.",
    )

    assert outcome.execution_status is RouteExecutionStatus.REJECTED
    assert not outcome.required_tool_completed
    assert not outcome.provider_call_completed
    assert outcome.delivery_required


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"plan_id": "", "plan_fingerprint": "f", "intent_id": "i"}, "CORRELATION"),
        (
            {
                "plan_id": "p",
                "plan_fingerprint": "f",
                "intent_id": "i",
                "decision_generation": 0,
            },
            "GENERATION",
        ),
    ],
)
def test_correlation_is_mandatory(kwargs, code) -> None:
    """An outcome cannot cross boundaries without plan correlation."""

    values = {
        "plan_id": "p",
        "plan_fingerprint": "f",
        "intent_id": "i",
        "decision_generation": 1,
        "execution_status": RouteExecutionStatus.SUCCESS,
        "result_kind": RouteExecutionResultKind.NONE,
    }
    values.update(kwargs)

    with pytest.raises(ValueError, match=code):
        RouteExecutionOutcome(**values)


def test_failure_status_requires_stable_code(plan) -> None:
    """Controlled failure cannot silently degrade into an unspecified result."""

    with pytest.raises(ValueError, match="FAILURE_CODE"):
        RouteExecutionOutcome(
            plan_id=plan.plan_id,
            plan_fingerprint=plan.plan_fingerprint,
            intent_id=plan.intent_id,
            decision_generation=plan.decision_generation,
            execution_status=RouteExecutionStatus.CONTROLLED_FAILURE,
            result_kind=RouteExecutionResultKind.FAILURE,
        )


def test_success_cannot_carry_failure_data(plan) -> None:
    """Success and failure data are mutually exclusive contract states."""

    with pytest.raises(ValueError, match="SUCCESS_HAS_FAILURE"):
        RouteExecutionOutcome.success(plan, provider_response="ok").__class__(
            plan_id=plan.plan_id,
            plan_fingerprint=plan.plan_fingerprint,
            intent_id=plan.intent_id,
            decision_generation=plan.decision_generation,
            execution_status=RouteExecutionStatus.SUCCESS,
            result_kind=RouteExecutionResultKind.PROVIDER_RESPONSE,
            failure_code="UNEXPECTED",
        )


def test_tool_completion_requires_a_named_tool(plan) -> None:
    """A tool completion signal remains attributable to its required tool."""

    with pytest.raises(ValueError, match="TOOL_NAME"):
        RouteExecutionOutcome.success(plan, required_tool_completed=True)


def test_outcome_is_frozen(plan) -> None:
    """Consumers cannot rewrite status or correlation after creation."""

    outcome = RouteExecutionOutcome.success(plan)
    with pytest.raises(FrozenInstanceError):
        outcome.execution_status = RouteExecutionStatus.CANCELLED


def test_metadata_is_detached_and_excludes_result_payloads(plan) -> None:
    """Transport metadata has correlation only and never embeds user content."""

    outcome = RouteExecutionOutcome.success(
        plan,
        provider_response="private reply",
        required_tool_result={"secret": "value"},
    )
    metadata = outcome.correlation_metadata()
    metadata["plan_id"] = "mutated"

    assert outcome.plan_id == "plan-1"
    assert "provider_response" not in metadata
    assert "required_tool_result" not in metadata
    assert outcome.correlation_metadata()["plan_id"] == "plan-1"


def test_event_attachment_is_idempotent_for_same_outcome(plan) -> None:
    """One outcome can be transported without assigning delivery ownership."""

    event = _Event()
    outcome = RouteExecutionOutcome.success(plan)
    attach_route_execution_outcome(event, outcome)
    attach_route_execution_outcome(event, outcome)

    assert event.get_extra(ROUTE_EXECUTION_OUTCOME_EXTRA_KEY) is outcome
    assert get_route_execution_outcome(event) is outcome


def test_event_attachment_rejects_second_outcome(plan) -> None:
    """A second execution result cannot overwrite the first event outcome."""

    event = _Event()
    attach_route_execution_outcome(event, RouteExecutionOutcome.success(plan))
    other = RouteExecutionOutcome.controlled_failure(
        plan, failure_code="TOOL_FAILED", failure_message="Retry later."
    )

    with pytest.raises(ValueError, match="DUPLICATE"):
        attach_route_execution_outcome(event, other)


def test_untyped_event_value_is_not_treated_as_an_outcome() -> None:
    """Consumers fail safely when legacy metadata has a wrong type."""

    event = _Event()
    event.set_extra(ROUTE_EXECUTION_OUTCOME_EXTRA_KEY, {"status": "SUCCESS"})

    assert get_route_execution_outcome(event) is None
