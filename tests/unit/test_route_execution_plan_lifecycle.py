"""Lifecycle contracts for event-bound immutable route execution plans."""

from __future__ import annotations

from dataclasses import replace

from astrbot.core.agent.route_execution_plan import (
    ROUTE_EXECUTION_PLAN_EXTRA_KEY,
    ROUTE_PLAN_STATE_EXTRA_KEY,
    RouteExecutionPlan,
    RoutePlanState,
    commit_route_execution_plan,
    consume_route_execution_plan,
    get_route_execution_plan,
    terminate_route_execution_plan,
)


class _Event:
    """Minimal event extra store used to exercise plan ownership contracts."""

    def __init__(self) -> None:
        self.extras: dict[str, object] = {}

    def get_extra(self, key: str, default: object = None) -> object:
        """Read an event extra.

        Args:
            key: Extra key.
            default: Value returned when the key is absent.

        Returns:
            Stored or default value.
        """

        return self.extras.get(key, default)

    def set_extra(self, key: str, value: object) -> None:
        """Store an event extra.

        Args:
            key: Extra key.
            value: Value to retain.
        """

        self.extras[key] = value


def _plan(*, state: RoutePlanState = RoutePlanState.COMMITTED) -> RouteExecutionPlan:
    """Build a deterministic plan suitable for lifecycle assertions.

    Args:
        state: Initial frozen lifecycle state.

    Returns:
        A valid immutable execution plan.
    """

    return RouteExecutionPlan.create(
        plan_id="plan-1",
        intent_id="intent-1",
        route_kind="TEXT",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="PROVIDER_REPLY",
        lifecycle_state=state,
    )


def test_created_plan_commits_once_then_reuses_exact_authority() -> None:
    """A created plan is committed once; exact later retries only reuse it."""

    event = _Event()
    created = _plan(state=RoutePlanState.CREATED)

    assert commit_route_execution_plan(event, created)[0]
    committed, reason = get_route_execution_plan(event)
    assert reason == ""
    assert committed is not None
    assert committed.lifecycle_state is RoutePlanState.COMMITTED
    assert event.get_extra(ROUTE_PLAN_STATE_EXTRA_KEY) == "COMMITTED"
    assert commit_route_execution_plan(event, committed) == (True, "ROUTE_PLAN_REUSED")


def test_second_different_commit_is_rejected_without_replacing_first_plan() -> None:
    """An event cannot silently accept a second route decision."""

    event = _Event()
    first = _plan()
    second = RouteExecutionPlan.create(
        plan_id="plan-2",
        intent_id="intent-1",
        route_kind="NATIVE_SEARCH",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini_native_search/gemini-3-flash",
        provider_protocol="GEMINI_NATIVE",
        execution_mode="PROVIDER_REPLY",
    )

    assert commit_route_execution_plan(event, first) == (True, "plan-1")
    assert commit_route_execution_plan(event, second) == (
        False,
        "ROUTE_PLAN_DUPLICATE_COMMIT",
    )
    assert event.get_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY) == first


def test_consume_and_terminate_are_monotonic_and_idempotent_for_reuse() -> None:
    """Only the COMMITTED -> CONSUMED -> TERMINAL lifecycle is accepted."""

    event = _Event()
    assert commit_route_execution_plan(event, _plan()) == (True, "plan-1")
    assert consume_route_execution_plan(event) == (True, "plan-1")
    assert consume_route_execution_plan(event) == (True, "ROUTE_PLAN_REUSED")
    assert terminate_route_execution_plan(event) == (True, "plan-1")
    assert terminate_route_execution_plan(event) == (True, "ROUTE_PLAN_REUSED")
    assert consume_route_execution_plan(event) == (
        False,
        "ROUTE_PLAN_INVALID_STATE",
    )


def test_terminate_before_consume_is_rejected() -> None:
    """Terminality cannot bypass the one consume transition."""

    event = _Event()
    assert commit_route_execution_plan(event, _plan()) == (True, "plan-1")

    assert terminate_route_execution_plan(event) == (
        False,
        "ROUTE_PLAN_INVALID_STATE",
    )


def test_fingerprint_and_state_projection_tampering_fail_closed() -> None:
    """Neither frozen plan fields nor their event-state projection are mutable."""

    event = _Event()
    plan = _plan()
    assert commit_route_execution_plan(event, plan) == (True, "plan-1")

    event.set_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, replace(plan, selected_tier="DEEP"))
    assert get_route_execution_plan(event) == (None, "ROUTE_PLAN_MUTATION_DETECTED")

    event = _Event()
    assert commit_route_execution_plan(event, plan) == (True, "plan-1")
    event.set_extra(ROUTE_PLAN_STATE_EXTRA_KEY, "TERMINAL")
    assert consume_route_execution_plan(event) == (
        False,
        "ROUTE_PLAN_MUTATION_DETECTED",
    )


def test_projection_is_a_detached_transport_copy() -> None:
    """Mutating a consumer projection does not mutate the execution authority."""

    plan = _plan()
    projection = plan.projection()
    projection["route_kind"] = "NATIVE_SEARCH"
    projection["fallback_policy"] = "ANY"

    assert plan.route_kind == "TEXT"
    assert plan.fallback_policy == "NONE"
    assert plan.projection()["route_kind"] == "TEXT"
