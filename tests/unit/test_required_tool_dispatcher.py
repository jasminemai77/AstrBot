"""Independent contracts for the mandatory capability-tool dispatcher."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from astrbot.core.agent.required_tool_dispatcher import (
    RequiredToolDispatcher,
    RequiredToolExecutionRequest,
)
from astrbot.core.agent.route_execution_plan import (
    CanonicalIntentFrame,
    RouteExecutionPlan,
)
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolOutcome
from astrbot.core.agent.tool_gateway import RunIdentity


class _Gateway:
    calls: list[tuple[str, dict]] = []
    outcome = ToolOutcome(status="success", content="capabilities")

    @classmethod
    async def invoke(cls, executor, tool, context, *, run_identity, **arguments):
        cls.calls.append((tool.name, arguments))
        yield cls.outcome


def _tool(name: str) -> FunctionTool:
    return FunctionTool(name=name, description=name, parameters={"type": "object"})


def _request(name: str, *, intent: CanonicalIntentFrame | None = None, **args):
    plan = RouteExecutionPlan.create(
        intent_id="intent",
        route_kind="CAPABILITY_QUERY",
        selected_tier="STANDARD",
        selected_provider_id="apinebula_gemini/gemini-3-flash",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="REQUIRED_TOOL_THEN_REPLY",
        required_tool_name=name,
        required_tool_mandatory=True,
        required_tool_arguments=tuple(args.items()),
    )
    return RequiredToolExecutionRequest(
        plan=plan,
        tool=_tool(name),
        run_context=ContextWrapper(context=SimpleNamespace(event=SimpleNamespace())),
        run_identity=RunIdentity("trace", "run", "runtime"),
        intent=intent,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "kwargs", "expected"),
    [
        ("list_capabilities", {}, {"limit": 10, "agent_visible_only": True}),
        (
            "search_capabilities",
            {"query": "Office"},
            {"query": "Office", "available_only": False},
        ),
        (
            "explain_capability",
            {"capability_id": "create_office_file"},
            {"capability_id": "create_office_file"},
        ),
    ],
)
async def test_dispatches_each_capability_operation_once(
    name, kwargs, expected
) -> None:
    """Each declared operation has one direct Gateway invocation and typed result."""

    _Gateway.calls = []
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_Gateway, tool_executor=lambda: None
    )

    result = await dispatcher.dispatch(_request(name, **kwargs))

    assert result.ok
    assert result.completed
    assert result.dispatch_count == 1
    assert _Gateway.calls == [(name, expected)]


@pytest.mark.asyncio
async def test_search_uses_detached_intent_target_when_plan_has_no_query() -> None:
    """Search arguments come from the committed frame, never a plugin method."""

    _Gateway.calls = []
    intent = CanonicalIntentFrame(
        intent_id="intent",
        primary_intent="CAPABILITY_QUERY",
        action_intent="SEARCH",
        target_object="Office plugin",
        domain_scope="CAPABILITY",
        freshness_requirement=False,
        external_source_requirement=False,
        explicit_source="",
        required_capability="Office plugin",
    )
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_Gateway, tool_executor=lambda: None
    )

    result = await dispatcher.dispatch(_request("search_capabilities", intent=intent))

    assert result.ok
    assert _Gateway.calls[0][1]["query"] == "Office plugin"


@pytest.mark.asyncio
async def test_failure_is_controlled_without_any_fallback() -> None:
    """Tool failure remains terminal and cannot select native/deep alternatives."""

    _Gateway.calls = []
    _Gateway.outcome = ToolOutcome(status="failed", error_code="tool_unavailable")
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_Gateway, tool_executor=lambda: None
    )

    result = await dispatcher.dispatch(_request("list_capabilities"))

    assert not result.ok
    assert result.dispatch_count == 1
    assert result.controlled_failure_reply
    assert not result.native_search_fallback
    assert not result.deep_model_fallback
    _Gateway.outcome = ToolOutcome(status="success", content="capabilities")


@pytest.mark.asyncio
async def test_rejects_tool_that_does_not_match_committed_plan() -> None:
    """An integration bug cannot use the dispatcher to run another tool."""

    request = _request("list_capabilities")
    request = RequiredToolExecutionRequest(
        plan=request.plan,
        tool=_tool("search_capabilities"),
        run_context=request.run_context,
        run_identity=request.run_identity,
    )
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_Gateway, tool_executor=lambda: None
    )

    result = await dispatcher.dispatch(request)

    assert result.error_code == "REQUIRED_TOOL_NOT_AUTHORIZED"
    assert result.dispatch_count == 0
