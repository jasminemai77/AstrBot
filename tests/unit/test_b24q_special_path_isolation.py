"""B2.4q special-path isolation contracts.

Contract IDs:
    S01: a completed native-search special request does not taint the next
        ordinary request.
    S02: ordinary/special/ordinary sequencing restores the ordinary boundary.
    S03: concurrent special and ordinary requests keep provider, tool, reply,
        and terminal ownership event-local.
    S04: concurrent required-tool requests do not cross-authorize each other.
    S05: a failed native-search claim cannot taint a later ordinary request.
    S06: concurrent native-search and required-tool special paths are isolated.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot.core.agent.required_tool_dispatcher import (
    RequiredToolDispatcher,
    RequiredToolExecutionRequest,
)
from astrbot.core.agent.route_execution_plan import RouteExecutionPlan
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolOutcome
from astrbot.core.agent.tool_gateway import RunIdentity
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _Event:
    """Small event surface used by the production native-search hook."""

    def __init__(self, origin: str, text: str) -> None:
        self.unified_msg_origin = origin
        self.message_str = text
        self.message_obj = SimpleNamespace(message=[])
        self._extras: dict[str, object] = {}

    def is_private_chat(self) -> bool:
        return True

    def get_sender_id(self) -> str:
        return self.unified_msg_origin.rsplit(":", 1)[-1]

    def get_platform_name(self) -> str:
        return "aiocqhttp"

    def get_extra(self, key: str, default=None):
        return self._extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        self._extras[key] = value


def _native_plugin(apply_route, claim) -> SemanticRouterPlugin:
    """Build a production plugin instance with only network edges replaced."""

    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.enabled = True
    plugin.router_execution_takeover_enabled = True
    plugin.router_direct_send_enabled = True
    plugin.router_native_search_claim_enabled = True
    plugin.control_plane = SimpleNamespace(apply_route=apply_route)
    plugin._claim_internal_native_search = claim
    return plugin


@pytest.mark.asyncio
async def test_s01_completed_special_request_does_not_taint_next_ordinary_request() -> None:
    """S01: native-search completion leaves no takeover state on another event."""

    calls: list[str] = []

    async def apply_route(event, text):
        calls.append(text)
        if text.startswith("special"):
            event.set_extra("internal_canary_native_search_active", True)
            return SimpleNamespace(provider_id="native-provider")
        return None

    claim = AsyncMock()
    plugin = _native_plugin(apply_route, claim)
    special = _Event("qq:private:special", "special search")
    ordinary = _Event("qq:private:ordinary", "ordinary hello")

    await plugin.claim_internal_native_search_before_plugins(special)
    await plugin.claim_internal_native_search_before_plugins(ordinary)

    assert calls == ["special search", "ordinary hello"]
    claim.assert_awaited_once_with(special, "special search")
    assert special.get_extra("internal_canary_native_search_active") is True
    assert ordinary.get_extra("internal_canary_native_search_active", False) is False
    assert ordinary.get_extra("standard_pipeline_suppressed", False) is False


@pytest.mark.asyncio
async def test_s02_ordinary_special_ordinary_sequence_restores_default_boundary() -> None:
    """S02: an ordinary request before and after a special request is identical."""

    async def apply_route(event, text):
        if text == "special":
            event.set_extra("internal_canary_native_search_active", True)
            return SimpleNamespace(provider_id="native-provider")
        return None

    plugin = _native_plugin(apply_route, AsyncMock())
    first = _Event("qq:private:first", "ordinary")
    special = _Event("qq:private:special", "special")
    second = _Event("qq:private:second", "ordinary")

    await plugin.claim_internal_native_search_before_plugins(first)
    await plugin.claim_internal_native_search_before_plugins(special)
    await plugin.claim_internal_native_search_before_plugins(second)

    for event in (first, second):
        assert event.get_extra("internal_canary_native_search_active", False) is False
        assert event.get_extra("standard_pipeline_suppressed", False) is False
        assert event.get_extra("canary_decision") is None


@pytest.mark.asyncio
async def test_s05_failed_native_search_does_not_taint_next_ordinary_request() -> None:
    """S05: a failed special claim leaves the next event on the ordinary path."""

    calls: list[str] = []

    async def apply_route(event, text):
        calls.append(text)
        if text == "special failure":
            event.set_extra("internal_canary_native_search_active", True)
            event.set_extra("canary_decision", {"provider_id": "native-provider"})
            return SimpleNamespace(provider_id="native-provider")
        return None

    claim = AsyncMock(side_effect=RuntimeError("controlled native-search boundary failure"))
    plugin = _native_plugin(apply_route, claim)
    failed_special = _Event("qq:private:failed-special", "special failure")
    ordinary = _Event("qq:private:ordinary-after-failure", "ordinary hello")

    with pytest.raises(RuntimeError, match="controlled native-search boundary failure"):
        await plugin.claim_internal_native_search_before_plugins(failed_special)

    await plugin.claim_internal_native_search_before_plugins(ordinary)

    assert calls == ["special failure", "ordinary hello"]
    claim.assert_awaited_once_with(failed_special, "special failure")
    assert ordinary.get_extra("internal_canary_native_search_active", False) is False
    assert ordinary.get_extra("canary_decision") is None
    assert ordinary.get_extra("standard_pipeline_suppressed", False) is False
    assert ordinary.get_extra("pipeline_reply_owner") is None
    assert ordinary.get_extra("route_terminal_owner") is None


@pytest.mark.asyncio
async def test_s03_concurrent_special_and_ordinary_events_keep_state_event_local() -> None:
    """S03: concurrent requests cannot inherit canary or reply ownership."""

    entered = asyncio.Event()
    release = asyncio.Event()

    async def apply_route(event, text):
        if text == "special":
            event.set_extra("internal_canary_native_search_active", True)
            entered.set()
            await release.wait()
            return SimpleNamespace(provider_id="native-provider")
        await entered.wait()
        return None

    claim = AsyncMock()
    plugin = _native_plugin(apply_route, claim)
    special = _Event("qq:private:special", "special")
    ordinary = _Event("qq:private:ordinary", "ordinary")

    special_task = asyncio.create_task(
        plugin.claim_internal_native_search_before_plugins(special)
    )
    ordinary_task = asyncio.create_task(
        plugin.claim_internal_native_search_before_plugins(ordinary)
    )
    await entered.wait()
    release.set()
    await asyncio.gather(special_task, ordinary_task)

    claim.assert_awaited_once_with(special, "special")
    assert ordinary.get_extra("internal_canary_native_search_active", False) is False
    assert ordinary.get_extra("standard_pipeline_suppressed", False) is False
    assert ordinary.get_extra("canary_decision") is None


class _ConcurrentGateway:
    """Gateway recording calls while allowing two independent dispatches."""

    calls: list[str] = []
    @classmethod
    async def invoke(cls, executor, tool, context, *, run_identity, **arguments):
        del executor, context, run_identity, arguments
        cls.calls.append(tool.name)
        await asyncio.sleep(0)
        yield ToolOutcome(status="success", content=tool.name)


class _BlockingConcurrentGateway:
    """Controlled ToolGateway edge that proves overlapping special requests."""

    calls: list[tuple[str, str, object]] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    @classmethod
    async def invoke(cls, executor, tool, context, *, run_identity, **arguments):
        """Record the production dispatcher inputs before yielding one outcome."""

        del executor, arguments
        cls.calls.append((tool.name, run_identity.trace_id, context.context.event))
        cls.entered.set()
        await cls.release.wait()
        yield ToolOutcome(status="success", content=tool.name)


def _required_request(name: str) -> RequiredToolExecutionRequest:
    arguments = {"query": "Office"} if name == "search_capabilities" else {}
    plan = RouteExecutionPlan.create(
        intent_id=f"intent-{name}",
        route_kind="CAPABILITY_QUERY",
        selected_tier="STANDARD",
        selected_provider_id="legacy-provider",
        provider_protocol="OPENAI_COMPAT",
        execution_mode="REQUIRED_TOOL_THEN_REPLY",
        required_tool_name=name,
        required_tool_mandatory=True,
        required_tool_arguments=tuple(arguments.items()),
    )
    return RequiredToolExecutionRequest(
        plan=plan,
        tool=FunctionTool(name=name, description=name, parameters={"type": "object"}),
        run_context=ContextWrapper(context=SimpleNamespace(event=SimpleNamespace())),
        run_identity=RunIdentity(f"trace-{name}", f"run-{name}", "runtime"),
    )


@pytest.mark.asyncio
async def test_s04_concurrent_required_tools_do_not_cross_authorize() -> None:
    """S04: concurrent special tool invocations remain one-shot and isolated."""

    _ConcurrentGateway.calls = []
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_ConcurrentGateway, tool_executor=lambda: None
    )

    first, second = await asyncio.gather(
        dispatcher.dispatch(_required_request("search_capabilities")),
        dispatcher.dispatch(_required_request("list_capabilities")),
    )

    assert first.ok and second.ok
    assert first.dispatch_count == second.dispatch_count == 1
    assert sorted(_ConcurrentGateway.calls) == ["list_capabilities", "search_capabilities"]


@pytest.mark.asyncio
async def test_s06_concurrent_native_search_and_required_tool_stay_isolated() -> None:
    """S06: different special paths overlap without sharing invocation state."""

    native_entered = asyncio.Event()
    release = asyncio.Event()

    async def apply_route(event, text):
        assert text == "native search"
        event.set_extra("internal_canary_native_search_active", True)
        event.set_extra("canary_decision", {"provider_id": "native-provider"})
        native_entered.set()
        await release.wait()
        return SimpleNamespace(provider_id="native-provider")

    native_claim = AsyncMock()
    plugin = _native_plugin(apply_route, native_claim)
    native_event = _Event("qq:private:native", "native search")
    tool_event = _Event("qq:private:tool", "capability search")
    request = _required_request("search_capabilities")
    request = RequiredToolExecutionRequest(
        plan=request.plan,
        tool=request.tool,
        run_context=ContextWrapper(context=SimpleNamespace(event=tool_event)),
        run_identity=request.run_identity,
    )
    _BlockingConcurrentGateway.calls = []
    _BlockingConcurrentGateway.entered = asyncio.Event()
    _BlockingConcurrentGateway.release = asyncio.Event()
    dispatcher = RequiredToolDispatcher(
        tool_gateway=_BlockingConcurrentGateway, tool_executor=lambda: None
    )

    native_task = asyncio.create_task(
        plugin.claim_internal_native_search_before_plugins(native_event)
    )
    tool_task = asyncio.create_task(dispatcher.dispatch(request))
    await native_entered.wait()
    await _BlockingConcurrentGateway.entered.wait()
    release.set()
    _BlockingConcurrentGateway.release.set()
    tool_result = await tool_task
    await native_task

    assert tool_result.ok and tool_result.dispatch_count == 1
    native_claim.assert_awaited_once_with(native_event, "native search")
    assert _BlockingConcurrentGateway.calls == [
        ("search_capabilities", "trace-search_capabilities", tool_event)
    ]
    assert native_event.get_extra("internal_canary_native_search_active") is True
    assert native_event.get_extra("canary_decision") == {"provider_id": "native-provider"}
    assert native_event.get_extra("required_tool_name") is None
    assert tool_event.get_extra("internal_canary_native_search_active", False) is False
    assert tool_event.get_extra("canary_decision") is None
    assert tool_event.get_extra("pipeline_reply_owner") is None
    assert tool_event.get_extra("route_terminal_owner") is None
