"""Focused B1 checks for Router ordinary-path authority boundaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from data.plugins.astrbot_plugin_semantic_router.control_plane import (
    AgentControlPlane,
    RoutePlan,
)
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _PrivateEvent:
    """Minimal private event for the early Native Search claim hook."""

    message_str = "latest public information"

    def is_private_chat(self) -> bool:
        """Report a private-chat event."""

        return True


@pytest.mark.asyncio
async def test_native_search_claim_is_disabled_without_all_b1_flags() -> None:
    """Ensure ordinary ingress cannot enter Router's direct Native Search path."""

    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.enabled = True
    plugin.router_execution_takeover_enabled = False
    plugin.router_direct_send_enabled = False
    plugin.router_native_search_claim_enabled = False
    plugin.control_plane = type("ControlPlane", (), {"apply_route": AsyncMock()})()

    await plugin.claim_internal_native_search_before_plugins(_PrivateEvent())

    plugin.control_plane.apply_route.assert_not_awaited()


@pytest.mark.asyncio
async def test_metadata_route_has_no_execution_lifecycle() -> None:
    """Ensure B1 attaches preferences without a RouteExecutionPlan or policy."""

    extras: dict[str, object] = {}
    event = SimpleNamespace(
        unified_msg_origin="test:private:1",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    plan = RoutePlan(
        route="standard",
        reason="external evidence",
        provider_id="preferred-provider",
        allowed_tools=["browser_search"],
        knowledge_mode="off",
        max_steps=3,
        tool_timeout_seconds=15,
        request_max_retries=0,
        output_chars=700,
        tool_required=False,
        principal=SimpleNamespace(principal_id="test:user"),
        model_tier="STANDARD",
        route_kind="NATIVE_SEARCH",
        intent=SimpleNamespace(intent_id="intent-1", native_search_vetoed=False),
    )
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.router_execution_takeover_enabled = False
    plane.build_route_plan = MagicMock(return_value=plan)
    plane.store = SimpleNamespace(audit_decision=MagicMock())

    result = await plane.apply_route(event, "latest public information")

    assert result is plan
    assert "route_execution_plan" not in extras
    assert "agent_execution_policy" not in extras
    assert extras["semantic_router_metadata"] == {
        "intent_id": "intent-1",
        "route_kind": "NATIVE_SEARCH",
        "preferred_tier": "STANDARD",
        "preferred_provider_id": "preferred-provider",
        "capability_candidates": ["browser_search"],
        "selected_capability": "",
        "search_required": True,
        "native_search_veto": False,
        "risk_level": 0.0,
    }


@pytest.mark.asyncio
async def test_metadata_only_route_does_not_create_provider_execution_state() -> None:
    """B1 metadata must not grant provider, tool, or terminal authority."""
    extras: dict[str, object] = {}
    event = SimpleNamespace(
        unified_msg_origin="test:private:metadata-only",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.router_execution_takeover_enabled = False
    plane.store = SimpleNamespace(audit_decision=MagicMock())
    plane.build_route_plan = MagicMock(
        return_value=SimpleNamespace(
            intent=None,
            route_kind="TEXT",
            model_tier="STANDARD",
            provider_id="provider",
            allowed_tools=["browser_search"],
            selected_tool="",
            semantic_confidence=0.5,
            principal=SimpleNamespace(principal_id="user"),
        )
    )

    result = await plane.apply_route(event, "hello")

    assert result is not None
    assert "agent_execution_policy" not in extras
    assert "route_execution_plan" not in extras
    assert "agent_control_tool_plan" not in extras
    assert extras["semantic_router_metadata"]["preferred_provider_id"] == "provider"


@pytest.mark.asyncio
async def test_disabled_router_with_no_route_keeps_event_unclaimed() -> None:
    """No Router classification must leave an ordinary event untouched."""
    extras: dict[str, object] = {}
    event = SimpleNamespace(
        unified_msg_origin="test:private:no-route",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.router_execution_takeover_enabled = False
    plane.build_route_plan = MagicMock(return_value=None)

    assert await plane.apply_route(event, "ordinary") is None
    assert extras == {}
