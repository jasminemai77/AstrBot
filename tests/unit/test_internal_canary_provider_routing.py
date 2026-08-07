"""Contracts for per-account internal provider canary routing."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from data.plugins.astrbot_plugin_semantic_router.control_plane import (
    AgentControlPlane,
    CanaryIdentityResolver,
    Principal,
)
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class ImageProcessorPlugin:
    """Minimal test-local stand-in for the optional image plugin contract."""

    def _vision_provider_for_event(self, event, fallback):
        decision = event.get_extra("canary_decision")
        if (
            getattr(decision, "target_match", False)
            and self.internal_canary_vision_verified
        ):
            return self.internal_canary_vision_provider_id
        return fallback


def _plane(sender_id: str) -> tuple[AgentControlPlane, dict]:
    """Build a small control-plane fixture with a canary-safe tool catalog."""

    extras: dict = {}
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "legacy-fast"
    plane.standard_provider = "legacy-standard"
    plane.internal_canary_enabled = True
    plane.internal_canary_account_id = "2831304142"
    plane.internal_canary_platform_ids = {"qq", "aiocqhttp"}
    plane.internal_canary_text_provider = "apinebula_gemini/gemini-3.5-flash"
    plane.internal_canary_vision_provider = "apinebula_gemini-image/gemini-3.5-flash"
    plane.internal_canary_vision_verified = False
    plane.canary_identity_resolver = CanaryIdentityResolver(
        {
            "internal_canary_enabled": True,
            "internal_canary_target_type": "QQ_ACCOUNT",
            "internal_canary_target_id": "2831304142",
            "internal_canary_platform_ids": ["qq", "aiocqhttp"],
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
        principal_id=f"qq:{sender_id}",
        platform_id="qq",
        sender_id=sender_id,
        role="member",
    )
    return plane, extras


def test_only_internal_account_receives_canary_text_provider() -> None:
    """Do not mutate provider routing for external users or groups."""

    for sender_id, expected_provider, active in (
        ("2831304142", "apinebula_gemini/gemini-3.5-flash", True),
        ("external", "legacy-fast", False),
    ):
        plane, extras = _plane(sender_id)
        event = SimpleNamespace(
            unified_msg_origin=f"qq:private:{sender_id}",
            message_obj=SimpleNamespace(message=[]),
            is_private_chat=lambda: True,
            get_sender_id=lambda: sender_id,
            get_group_id=lambda: "compatibility-only-group-id",
            get_platform_id=lambda: "qq-runtime-instance",
            get_platform_name=lambda: "aiocqhttp",
            get_extra=lambda key, default=None: extras.get(key, default),
            set_extra=lambda key, value: extras.__setitem__(key, value),
        )

        plan = plane.build_route_plan(event, "你好")

        assert plan is not None
        assert plan.provider_id == expected_provider
        assert extras["internal_canary_active"] is active


def test_vision_canary_stays_disabled_until_capability_is_verified() -> None:
    """Vision must use the legacy provider while model capability is unknown."""

    plugin = ImageProcessorPlugin.__new__(ImageProcessorPlugin)
    plugin.internal_canary_account_id = "2831304142"
    plugin.internal_canary_vision_provider_id = (
        "apinebula_gemini-image/gemini-3.5-flash"
    )
    plugin.internal_canary_vision_verified = False
    canary_event = SimpleNamespace(
        get_sender_id=lambda: "2831304142",
        get_extra=lambda key, default=None: (
            SimpleNamespace(target_match=True) if key == "canary_decision" else default
        ),
    )
    external_event = SimpleNamespace(
        get_sender_id=lambda: "external",
        get_extra=lambda key, default=None: (
            SimpleNamespace(target_match=False) if key == "canary_decision" else default
        ),
    )

    assert (
        plugin._vision_provider_for_event(canary_event, "legacy-vision")
        == "legacy-vision"
    )
    plugin.internal_canary_vision_verified = True
    assert (
        plugin._vision_provider_for_event(canary_event, "legacy-vision")
        == "apinebula_gemini-image/gemini-3.5-flash"
    )
    assert (
        plugin._vision_provider_for_event(external_event, "legacy-vision")
        == "legacy-vision"
    )


def test_only_internal_realtime_search_uses_native_provider() -> None:
    """Native search cannot leak into ordinary requests or external accounts."""

    plane, extras = _plane("2831304142")
    plane.internal_canary_native_search_provider = (
        "apinebula_gemini_native_search/gemini-3.5-flash"
    )
    plane.internal_canary_native_search_verified = True
    event = SimpleNamespace(
        unified_msg_origin="qq:private:2831304142",
        message_obj=SimpleNamespace(message=[]),
        is_private_chat=lambda: True,
        get_sender_id=lambda: 2831304142,
        get_group_id=lambda: "compatibility-only-group-id",
        get_platform_id=lambda: "qq-runtime-instance",
        get_platform_name=lambda: "aiocqhttp",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )

    plan = plane.build_route_plan(event, "search latest Gemini API update")

    assert plan is not None
    assert plan.provider_id == "apinebula_gemini_native_search/gemini-3.5-flash"
    assert plan.allowed_tools == []
    assert extras["internal_canary_native_search_active"] is True
    decision = extras["canary_decision"]
    assert decision.target_match is True
    assert decision.target_type == "QQ_ACCOUNT"


def test_internal_chinese_search_uses_native_provider() -> None:
    """The real Chinese canary prompt activates the native-search route."""
    plane, extras = _plane("2831304142")
    plane.internal_canary_native_search_provider = (
        "apinebula_gemini_native_search/gemini-3.5-flash"
    )
    plane.internal_canary_native_search_verified = True
    event = SimpleNamespace(
        unified_msg_origin="qq:private:2831304142",
        message_obj=SimpleNamespace(message=[]),
        is_private_chat=lambda: True,
        get_sender_id=lambda: "2831304142",
        get_group_id=lambda: "",
        get_platform_id=lambda: "qq-runtime-instance",
        get_platform_name=lambda: "aiocqhttp",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )

    plan = plane.build_route_plan(
        event, "搜索 Gemini API 最近一次官方更新，简要说明并给出来源。"
    )

    assert plan is not None
    assert plan.provider_id == "apinebula_gemini_native_search/gemini-3.5-flash"
    assert extras["internal_canary_native_search_active"] is True


def test_identity_resolver_normalizes_private_sender_without_using_group_id() -> None:
    """An integer private sender matches the string account target exactly once."""

    resolver = CanaryIdentityResolver(
        {
            "internal_canary_enabled": True,
            "internal_canary_target_type": "QQ_ACCOUNT",
            "internal_canary_target_id": " 2831304142 ",
            "internal_canary_platform_ids": ["aiocqhttp"],
        }
    )
    event = SimpleNamespace(
        is_private_chat=lambda: True,
        get_sender_id=lambda: 2831304142,
        get_group_id=lambda: "99999999",
        get_platform_id=lambda: "production-onebot-instance",
        get_platform_name=lambda: "aiocqhttp",
    )

    decision = resolver.resolve(
        event,
        text_provider="apinebula_gemini/gemini-3.5-flash",
        native_search_provider="apinebula_gemini_native_search/gemini-3.5-flash",
        legacy_fallback_provider="google_gemini_bot/gemini-3.5-flash",
    )

    assert decision.target_match is True
    assert decision.event_identity_type == "QQ_ACCOUNT"
    assert decision.match_reason == "NORMALIZED_IDENTITY_MATCH"


def test_identity_resolver_supports_group_targets_without_private_group_fallback() -> (
    None
):
    """QQ_GROUP targets require a real group event and normalized group ID."""

    resolver = CanaryIdentityResolver(
        {
            "internal_canary_enabled": True,
            "internal_canary_target_type": "QQ_GROUP",
            "internal_canary_target_id": " 777 ",
            "internal_canary_platform_ids": ["aiocqhttp"],
        }
    )
    group_event = SimpleNamespace(
        is_private_chat=lambda: False,
        get_sender_id=lambda: "2831304142",
        get_group_id=lambda: 777,
        get_platform_id=lambda: "qq-runtime-instance",
        get_platform_name=lambda: "aiocqhttp",
    )
    private_event = SimpleNamespace(
        is_private_chat=lambda: True,
        get_sender_id=lambda: "2831304142",
        get_group_id=lambda: "777",
        get_platform_id=lambda: "qq-runtime-instance",
        get_platform_name=lambda: "aiocqhttp",
    )

    group_decision = resolver.resolve(
        group_event,
        text_provider="text",
        native_search_provider="native",
        legacy_fallback_provider="legacy",
    )
    private_decision = resolver.resolve(
        private_event,
        text_provider="text",
        native_search_provider="native",
        legacy_fallback_provider="legacy",
    )

    assert group_decision.target_match is True
    assert private_decision.target_match is False
    assert private_decision.match_reason == "TARGET_TYPE_MISMATCH"


@pytest.mark.asyncio
async def test_native_search_failure_uses_only_one_anysearch_fallback() -> None:
    """A failed native request may make one AnySearch call, never browser search."""

    extras: dict = {}
    event = SimpleNamespace(
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
    )
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin._fetch_anysearch_result = _one_anysearch_result
    plugin._format_search_success = lambda query, result: f"fallback:{query}"

    first = await plugin._native_search_anysearch_fallback(event, "latest update")
    second = await plugin._native_search_anysearch_fallback(event, "latest update")

    assert first == "fallback:latest update"
    assert "不会重复" in second
    assert extras["anysearch_fallback_used"] is True
    assert extras["anysearch_fallback_attempt_count"] == 1
    assert extras["native_grounding_evidence_present"] is False


async def _one_anysearch_result(event, query: str) -> dict:
    """Return one controlled AnySearch result for the fallback contract test."""

    del event, query
    return {"ok": True, "engine": "anysearch", "content": "verified"}


@pytest.mark.asyncio
async def test_native_search_claim_precedes_legacy_plugin_dispatch() -> None:
    """The production handler claims T2 before ordinary plugin handlers run."""

    extras: dict[str, object] = {}

    async def apply_route(event, text):
        del text
        event.set_extra("internal_canary_native_search_active", True)
        return SimpleNamespace(
            provider_id="apinebula_gemini_native_search/gemini-3.5-flash"
        )

    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.enabled = True
    plugin.router_execution_takeover_enabled = True
    plugin.router_direct_send_enabled = True
    plugin.router_native_search_claim_enabled = True
    plugin.control_plane = SimpleNamespace(apply_route=apply_route)
    plugin._native_search_anysearch_fallback = _one_anysearch_result
    plugin._execute_claimed_native_search = AsyncMock()
    event = SimpleNamespace(
        message_str="[T2-current] search latest Gemini API update",
        unified_msg_origin="aiocqhttp:private:canary",
        is_private_chat=lambda: True,
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
        should_call_llm=lambda value: extras.__setitem__("call_llm", value),
    )

    await plugin.claim_internal_native_search_before_plugins(event)

    assert extras["call_llm"] is True
    assert extras["native_search_control"] == {
        **extras["native_search_control"],
        "state": "CLAIMED",
        "case_id": "native_search",
    }
    assert extras["standard_pipeline_suppressed"] is True
    plugin._execute_claimed_native_search.assert_awaited_once()
