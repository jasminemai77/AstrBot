"""Red tests for malformed Router semantic metadata boundaries.

These tests intentionally exercise untrusted event extras.  The Router should
degrade to its ordinary advisory path when metadata is malformed instead of
raising while coercing confidence values.
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_semantic_router.control_plane import (
    AgentControlPlane,
    CanaryIdentityResolver,
    Principal,
)
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


def _plane_with_event_extras(extras: dict) -> tuple[AgentControlPlane, SimpleNamespace]:
    """Build a minimal control plane and event carrying caller metadata."""

    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "legacy-fast"
    plane.standard_provider = "legacy-standard"
    plane.internal_canary_enabled = False
    plane.internal_canary_account_id = ""
    plane.internal_canary_platform_ids = set()
    plane.internal_canary_text_provider = ""
    plane.internal_canary_vision_provider = ""
    plane.internal_canary_vision_verified = False
    plane.canary_identity_resolver = CanaryIdentityResolver(
        {
            "internal_canary_enabled": False,
            "internal_canary_target_type": "QQ_ACCOUNT",
            "internal_canary_target_id": "",
            "internal_canary_platform_ids": [],
        }
    )
    plane._provider_breakers = {}
    plane._tool_breakers = {}
    plane.store = SimpleNamespace(
        get_mode=lambda principal_id, umo: None,
        capabilities=lambda active_only=False: [],
        capability=lambda name: None,
    )
    plane.resolve_principal = lambda event: Principal(
        principal_id="qq:external",
        platform_id="qq",
        sender_id="external",
        role="member",
    )
    event = SimpleNamespace(
        unified_msg_origin="qq:private:external",
        message_obj=SimpleNamespace(message=[]),
        is_private_chat=lambda: True,
        get_sender_id=lambda: "external",
        get_group_id=lambda: "",
        get_platform_id=lambda: "qq",
        get_platform_name=lambda: "aiocqhttp",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    return plane, event


@pytest.mark.parametrize(
    "extra_key, metadata",
    [
        (
            "semantic_router_semantic_state",
            {"intent": "chat", "confidence": "not-a-number"},
        ),
        (
            "semantic_router_intent_plan",
            {"intent": "chat", "confidence": "not-a-number"},
        ),
    ],
    ids=["malformed-state-confidence", "malformed-plan-confidence"],
)
def test_malformed_confidence_metadata_does_not_raise(extra_key: str, metadata: dict) -> None:
    """Malformed confidence is ignored and cannot crash ordinary routing."""

    plane, event = _plane_with_event_extras({extra_key: metadata})

    # Expected post-fix behavior: malformed advisory metadata is ignored.
    # On the current candidate this raises ValueError, so this is a red test.
    plan = plane.build_route_plan(event, "hello")

    assert plan is None or plan.provider_id == "legacy-fast"


@pytest.mark.parametrize(
    "metadata",
    [None, [], "malformed"],
    ids=["state-none", "state-list", "state-string"],
)
def test_malformed_semantic_state_shape_does_not_change_route(metadata: object) -> None:
    """Non-mapping semantic state is treated as absent advisory metadata."""

    plane, event = _plane_with_event_extras(
        {"semantic_router_semantic_state": metadata}
    )

    plan = plane.build_route_plan(event, "hello")

    assert plan is None or plan.provider_id == "legacy-fast"


@pytest.mark.asyncio
@pytest.mark.parametrize("confidence", ["NaN", "Infinity", "-Infinity", 2.0, -1.0])
async def test_planner_confidence_is_fail_safe(confidence: object) -> None:
    """Planner confidence cannot elevate malformed advisory metadata."""

    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.semantic_planner_provider_id = "planner"
    plugin.semantic_planner_timeout = 1.0
    plugin._current_provider_id = lambda event: "planner"
    plugin._scope_info = lambda event: {"group_id": "", "conversation_key": "qq:private"}
    plugin.context = SimpleNamespace(
        llm_generate=AsyncMock(
            return_value=SimpleNamespace(
                completion_text=json.dumps(
                    {"intent": "chat", "confidence": confidence},
                    allow_nan=True,
                )
            )
        )
    )
    event = SimpleNamespace(set_extra=lambda *_args: None)

    result = await plugin._plan_semantic_intent(event, "hello")

    assert result is not None
    assert result["confidence"] == 0.0
