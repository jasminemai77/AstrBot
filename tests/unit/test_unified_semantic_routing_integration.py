"""Integration-style contracts across routing, plan lifecycle, and dispatch."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.agent.model_tier_policy import LLMCallRole
from astrbot.core.agent.required_tool_dispatcher import (
    RequiredToolDispatcher,
    RequiredToolExecutionRequest,
)
from astrbot.core.agent.route_execution_plan import (
    ROUTE_EXECUTION_PLAN_EXTRA_KEY,
    RouteExecutionPlan,
    commit_route_execution_plan,
    consume_route_execution_plan,
    get_route_execution_plan,
    provider_protocol,
    validate_route_execution_plan,
)
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolOutcome
from astrbot.core.agent.tool_gateway import RunIdentity
from tests.unit.test_model_tier_and_capability_discovery import _event, _plane


class _RecordingGateway:
    """Gateway double retaining the actual dispatcher boundary and arguments."""

    calls: list[tuple[str, dict[str, object]]] = []
    outcome = ToolOutcome(status="success", content="catalog payload")

    @classmethod
    async def invoke(cls, _executor, tool, _context, *, run_identity, **arguments):
        """Record the one authoritative gateway invocation.

        Args:
            _executor: FunctionToolManager-owned executor argument.
            tool: Exact registered function tool.
            _context: Event context passed to the gateway.
            run_identity: Trace/run identity for the operation.
            **arguments: Schema arguments built from the immutable plan.
        """

        assert run_identity.run_id
        cls.calls.append((tool.name, arguments))
        yield cls.outcome


def _committed_capability_request(message: str):
    """Route a message, commit its execution authority, and build a dispatch request."""

    event = _event()
    route = _plane().build_route_plan(event, message)
    assert route is not None
    assert route.route_kind == "CAPABILITY_QUERY"
    plan = RouteExecutionPlan.create(
        intent_id=route.intent.intent_id,
        route_kind=route.route_kind,
        selected_tier=route.model_tier,
        selected_provider_id=route.provider_id,
        provider_protocol=provider_protocol(route.provider_id),
        execution_mode="REQUIRED_TOOL_THEN_REPLY",
        required_tool_name=route.selected_tool,
        required_tool_mandatory=True,
        reply_provider_id=route.provider_id,
        reply_provider_protocol=provider_protocol(route.provider_id),
        required_tool_arguments=(
            (("limit", "10"),)
            if route.selected_tool == "list_capabilities"
            else (("query", route.intent.required_capability),)
            if route.selected_tool == "search_capabilities"
            else (("capability_id", route.intent.required_capability),)
        ),
    )
    assert commit_route_execution_plan(event, plan)[0]
    event.set_extra(
        "agent_execution_policy",
        {**plan.projection(), "provider_id": plan.selected_provider_id},
    )
    return event, route, plan


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "operation", "expected_arguments"),
    [
        (
            "list available plugin capabilities",
            "list_capabilities",
            {"limit": 10, "agent_visible_only": True},
        ),
        (
            "search Office plugin capabilities",
            "search_capabilities",
            {"query": "Office", "available_only": False},
        ),
        (
            "explain create_office_file availability",
            "explain_capability",
            {"capability_id": "create_office_file"},
        ),
    ],
)
async def test_capability_route_commit_dispatches_exactly_one_planned_tool(
    message: str, operation: str, expected_arguments: dict[str, object]
) -> None:
    """The real route -> immutable plan -> Gateway contract dispatches once."""

    event, route, plan = _committed_capability_request(message)
    assert route.selected_tool == operation
    assert plan.required_tool_name == operation
    _RecordingGateway.calls = []
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_RecordingGateway, tool_executor=lambda: None
    )
    result = await dispatcher.dispatch(
        RequiredToolExecutionRequest(
            plan=plan,
            tool=FunctionTool(
                name=operation,
                description=operation,
                parameters={"type": "object"},
            ),
            run_context=ContextWrapper(context=SimpleNamespace(event=event)),
            run_identity=RunIdentity("trace", plan.plan_id, "test-runtime"),
            intent=route.intent,
        )
    )

    assert result.ok and result.dispatch_count == 1
    assert _RecordingGateway.calls == [(operation, expected_arguments)]
    assert not event.get_extra("route_plan_required_tool_completed", False)


@pytest.mark.asyncio
async def test_dispatch_then_consume_allows_only_the_committed_primary_reply() -> None:
    """Tool completion, plan consume, then a matching Gemini reply is ordered."""

    event, route, plan = _committed_capability_request(
        "search Office plugin capabilities"
    )
    _RecordingGateway.calls = []
    result = await RequiredToolDispatcher(
        tool_gateway=_RecordingGateway, tool_executor=lambda: None
    ).dispatch(
        RequiredToolExecutionRequest(
            plan=plan,
            tool=FunctionTool(
                name=route.selected_tool,
                description="search",
                parameters={"type": "object"},
            ),
            run_context=ContextWrapper(context=SimpleNamespace(event=event)),
            run_identity=RunIdentity("trace", plan.plan_id, "test-runtime"),
            intent=route.intent,
        )
    )
    assert result.ok
    event.set_extra("route_plan_required_tool_completed", True)
    assert consume_route_execution_plan(event) == (True, plan.plan_id)
    consumed, reason = get_route_execution_plan(event)
    assert reason == "" and consumed is not None
    assert consumed.plan_id == plan.plan_id
    assert validate_route_execution_plan(
        event,
        actual_provider_id=plan.reply_provider_id,
        actual_protocol=plan.reply_provider_protocol,
        primary_reply=True,
        call_role=LLMCallRole.PRIMARY_REPLY,
    ) == (True, "")


@pytest.mark.asyncio
async def test_required_tool_failure_has_no_native_or_deep_fallback() -> None:
    """A Gateway failure is the controlled terminal branch, not a new route."""

    event, route, plan = _committed_capability_request("list plugin capabilities")
    _RecordingGateway.outcome = ToolOutcome(status="failed", error_code="offline")
    try:
        result = await RequiredToolDispatcher(
            tool_gateway=_RecordingGateway, tool_executor=lambda: None
        ).dispatch(
            RequiredToolExecutionRequest(
                plan=plan,
                tool=FunctionTool(
                    name=route.selected_tool,
                    description="list",
                    parameters={"type": "object"},
                ),
                run_context=ContextWrapper(context=SimpleNamespace(event=event)),
                run_identity=RunIdentity("trace", plan.plan_id, "test-runtime"),
                intent=route.intent,
            )
        )
    finally:
        _RecordingGateway.outcome = ToolOutcome(status="success", content="catalog")

    assert not result.ok and result.controlled_failure_reply
    assert not result.native_search_fallback and not result.deep_model_fallback
    assert (
        event.get_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY).route_kind == "CAPABILITY_QUERY"
    )


def test_committed_plan_blocks_unclassified_and_sidecar_reply_calls() -> None:
    """Only an explicitly primary role may consume the committed reply binding."""

    event, _route, plan = _committed_capability_request("list plugin capabilities")
    assert validate_route_execution_plan(
        event,
        actual_provider_id=plan.reply_provider_id,
        actual_protocol=plan.reply_provider_protocol,
        call_role=LLMCallRole.LEGACY_UNCLASSIFIED,
    ) == (False, "ROUTE_PLAN_LEGACY_UNCLASSIFIED_BLOCKED")
    assert validate_route_execution_plan(
        event,
        actual_provider_id=plan.reply_provider_id,
        actual_protocol=plan.reply_provider_protocol,
        primary_reply=True,
        call_role=LLMCallRole.SIDECAR_ANALYSIS,
    ) == (False, "ROUTE_PLAN_CALL_ROLE_MISMATCH")


def test_non_canary_capability_request_keeps_legacy_tools_and_no_plan() -> None:
    """The new capability dispatcher remains absent for a non-canary principal."""

    event = _event("external")
    route = _plane().build_route_plan(event, "search Office plugin capabilities")

    assert route is not None
    assert route.route_kind != "CAPABILITY_QUERY"
    assert not {"list_capabilities", "search_capabilities", "explain_capability"} & set(
        route.allowed_tools
    )
    assert event.get_extra(ROUTE_EXECUTION_PLAN_EXTRA_KEY) is None


def test_unplanned_multimodal_event_keeps_validation_passthrough() -> None:
    """A legacy multimodal event without a plan keeps its original provider behavior."""

    event = _event()
    event.message_obj.message = [type("Image", (), {})()]

    assert validate_route_execution_plan(
        event,
        actual_provider_id="legacy-vision-provider",
        actual_protocol="CONFIGURED",
        primary_reply=True,
        call_role=LLMCallRole.LEGACY_UNCLASSIFIED,
    ) == (True, "")
