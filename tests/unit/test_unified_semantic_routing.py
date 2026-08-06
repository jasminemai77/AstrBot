"""Focused contracts for deterministic semantic route authority."""

from __future__ import annotations

from dataclasses import replace

from astrbot.core.agent.model_tier_policy import ModelTier, ProviderBindingResolver
from astrbot.core.agent.route_execution_plan import (
    ROUTE_EXECUTION_PLAN_EXTRA_KEY,
    RouteExecutionPlan,
    provider_protocol,
    validate_route_execution_plan,
)
from tests.unit.test_model_tier_and_capability_discovery import _event, _plane


def _attach(event, plan: RouteExecutionPlan) -> None:
    """Attach a plan and exact transport projection to a test event."""

    event.set_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, plan)
    event.set_extra(
        "agent_execution_policy",
        {
            **plan.projection(),
            "provider_id": plan.selected_provider_id,
        },
    )


def test_capability_route_precedes_native_search() -> None:
    """Internal capability requests use the mandatory local catalog tool."""

    plan = _plane().build_route_plan(_event(), "search Office plugin capabilities")

    assert plan is not None
    assert plan.route_kind == "CAPABILITY_QUERY"
    assert plan.selected_tool == "search_capabilities"
    assert plan.allowed_tools == ["search_capabilities"]


def test_internal_scopes_veto_native_search_without_fake_executor() -> None:
    """Local, conversation, and memory targets are never web-search routes."""

    plane = _plane()
    for request in ("search my local files", "search chat history", "search my memory"):
        plan = plane.build_route_plan(_event(), request)
        assert plan is not None
        assert plan.route_kind == "TEXT"
        assert plan.intent is not None
        assert plan.intent.native_search_vetoed


def test_true_external_query_keeps_native_search() -> None:
    """The tightened gate still admits a well-evidenced external request."""

    plan = _plane().build_route_plan(
        _event(), "search the latest Gemini API update from an official source"
    )

    assert plan is not None
    assert plan.route_kind == "NATIVE_SEARCH"


def test_mixed_intent_commits_zero_execution_route() -> None:
    """Mixed capability/external intent cannot partially execute."""

    plan = _plane().build_route_plan(
        _event(), "search Office plugin capabilities and latest Gemini API update"
    )

    assert plan is not None
    assert plan.route_kind == "MIXED_ROUTE_UNSUPPORTED"
    assert not plan.allowed_tools
    assert not plan.tool_required


def test_required_tool_blocks_primary_reply_until_completed() -> None:
    """Capability reply providers are inaccessible before required tool success."""

    event = _event()
    plan = RouteExecutionPlan.create(
        intent_id="intent",
        route_kind="CAPABILITY_QUERY",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="REQUIRED_TOOL_THEN_REPLY",
        required_tool_name="search_capabilities",
        required_tool_mandatory=True,
    )
    _attach(event, plan)

    assert validate_route_execution_plan(
        event,
        actual_provider_id=plan.selected_provider_id,
        actual_protocol=provider_protocol(plan.selected_provider_id),
        primary_reply=True,
    ) == (False, "ROUTE_PLAN_REQUIRED_TOOL_INCOMPLETE")
    assert validate_route_execution_plan(
        event, actual_tool_name="list_capabilities"
    ) == (False, "ROUTE_PLAN_EXECUTION_MISMATCH")

    event.set_extra("route_plan_required_tool_completed", True)
    assert validate_route_execution_plan(
        event,
        actual_provider_id=plan.selected_provider_id,
        actual_protocol=provider_protocol(plan.selected_provider_id),
        primary_reply=True,
    ) == (True, "")


def test_projection_tampering_and_duplicate_commit_fail_closed() -> None:
    """Policy is a projection, so changing it never changes execution authority."""

    event = _event()
    plan = RouteExecutionPlan.create(
        intent_id="intent",
        route_kind="TEXT",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="PROVIDER_REPLY",
    )
    _attach(event, plan)
    event.get_extra("agent_execution_policy")["provider_id"] = "other-provider"
    assert validate_route_execution_plan(
        event,
        actual_provider_id="other-provider",
        actual_protocol="CONFIGURED",
        primary_reply=True,
    ) == (False, "ROUTE_PLAN_MUTATION_DETECTED")

    event.set_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY, replace(plan, selected_tier="DEEP"))
    assert validate_route_execution_plan(event) == (
        False,
        "ROUTE_PLAN_MUTATION_DETECTED",
    )


def test_projection_lock_tampering_is_detected() -> None:
    """The mutable policy projection cannot disable an immutable plan lock."""

    event = _event()
    plan = RouteExecutionPlan.create(
        intent_id="intent",
        route_kind="TEXT",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="PROVIDER_REPLY",
    )
    _attach(event, plan)
    event.get_extra("agent_execution_policy")["provider_selection_locked"] = False

    assert validate_route_execution_plan(event) == (
        False,
        "ROUTE_PLAN_MUTATION_DETECTED",
    )


def test_provider_binding_resolver_uses_route_not_request_text() -> None:
    """Provider selection has no raw-text input and cannot select a route."""

    assert (
        ProviderBindingResolver.resolve(
            "NATIVE_SEARCH",
            ModelTier.STANDARD,
            fast_text_provider="fast",
            standard_text_provider="standard",
            deep_text_provider="deep",
            standard_native_provider="native-standard",
            deep_native_provider="native-deep",
        )
        == "native-standard"
    )
