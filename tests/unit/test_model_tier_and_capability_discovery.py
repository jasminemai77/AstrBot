import asyncio
from types import SimpleNamespace

import pytest

from astrbot.core.agent.model_tier_policy import ModelTier, ModelTierPolicy
from astrbot.core.agent.tool import FunctionTool
from astrbot.core.star.capability_index import CapabilityIndex
from astrbot.core.star.extension_points import ExtensionPointRegistry
from astrbot.core.star.star import StarMetadata, star_map
from astrbot.core.star.star_handler import (
    EventType,
    StarHandlerMetadata,
    star_handlers_registry,
)
from data.plugins.astrbot_plugin_semantic_router.control_plane import (
    AgentControlPlane,
    CanaryIdentityResolver,
    Principal,
)


class _Context:
    def __init__(self) -> None:
        self.tool = FunctionTool(
            name="search_catalog",
            description="Search the catalog.",
            parameters={"type": "object", "properties": {}},
            handler_module_path="plugins.test_plugin.main",
        )
        self.manager = SimpleNamespace(func_list=[self.tool])
        self.registry = ExtensionPointRegistry()
        self.registered_web_apis = [("/test", object(), ["GET"], "Test API")]

    def get_llm_tool_manager(self):
        return self.manager

    def get_extension_point_registry(self):
        return self.registry

    def get_all_providers(self):
        return [
            SimpleNamespace(
                provider_config={
                    "id": "apinebula_gemini/gemini-3-flash",
                    "model": "gemini-3-flash",
                    "enable": True,
                }
            )
        ]


def _plane() -> AgentControlPlane:
    config = {
        "internal_canary_enabled": True,
        "internal_canary_account_id": "2831304142",
        "internal_canary_target_type": "QQ_ACCOUNT",
        "internal_canary_target_id": "2831304142",
        "internal_canary_platform_ids": ["aiocqhttp"],
        "internal_canary_text_provider": "apinebula_gemini/gemini-3-flash",
        "internal_canary_native_search_provider": "apinebula_gemini_native_search/gemini-3-flash",
        "internal_canary_native_search_verified": True,
        "canary_fast_text_provider_id": "apinebula_gemini/gemini-2.5-flash",
        "canary_standard_text_provider_id": "apinebula_gemini/gemini-3-flash",
        "canary_deep_text_provider_id": "apinebula_gemini/gemini-3.5-flash",
        "canary_standard_native_search_provider_id": "apinebula_gemini_native_search/gemini-3-flash",
        "canary_deep_native_search_provider_id": "apinebula_gemini_native_search/gemini-3.5-flash",
        "control_plane_fast_provider": "legacy-fast",
        "control_plane_standard_provider": "legacy-standard",
        "control_plane_enabled": True,
        "control_plane_shadow_mode": False,
    }
    plane = AgentControlPlane.__new__(AgentControlPlane)
    plane.enforce = True
    plane.fast_provider = "legacy-fast"
    plane.standard_provider = "legacy-standard"
    plane.internal_canary_enabled = True
    plane.internal_canary_text_provider = config["internal_canary_text_provider"]
    plane.internal_canary_native_search_provider = config[
        "internal_canary_native_search_provider"
    ]
    plane.canary_fast_text_provider_id = config["canary_fast_text_provider_id"]
    plane.canary_standard_text_provider_id = config["canary_standard_text_provider_id"]
    plane.canary_deep_text_provider_id = config["canary_deep_text_provider_id"]
    plane.canary_standard_native_search_provider_id = config[
        "canary_standard_native_search_provider_id"
    ]
    plane.canary_deep_native_search_provider_id = config[
        "canary_deep_native_search_provider_id"
    ]
    plane.internal_canary_native_search_verified = True
    plane.internal_canary_vision_provider = ""
    plane.internal_canary_vision_verified = False
    plane.canary_identity_resolver = CanaryIdentityResolver(config)
    plane._provider_breakers = {}
    plane._tool_breakers = {}
    plane.store = SimpleNamespace(
        get_mode=lambda *_args: None,
        capabilities=lambda **_kwargs: [],
        capability=lambda *_args: None,
    )
    plane.resolve_principal = lambda _event: Principal(
        principal_id="qq:2831304142",
        platform_id="qq",
        sender_id="2831304142",
        role="member",
    )
    return plane


def _event(sender_id="2831304142"):
    extras = {}
    return SimpleNamespace(
        unified_msg_origin=f"aiocqhttp:private:{sender_id}",
        message_obj=SimpleNamespace(message=[]),
        is_private_chat=lambda: True,
        get_sender_id=lambda: sender_id,
        get_group_id=lambda: "",
        get_platform_id=lambda: "aiocqhttp",
        get_platform_name=lambda: "aiocqhttp",
        get_extra=lambda key, default=None: extras.get(key, default),
        set_extra=lambda key, value: extras.__setitem__(key, value),
        extras=extras,
    )


def test_model_tier_policy_is_deterministic_without_escalation():
    assert (
        ModelTierPolicy.decide(
            route_kind="TEXT",
            background_task=True,
            explicit_depth_request=True,
            code_or_architecture_intent=True,
            multi_source_strict_requirement=True,
            estimated_context_size=99999,
            strict_structured_output=True,
        ).tier
        is ModelTier.FAST
    )
    assert (
        ModelTierPolicy.decide(
            route_kind="TEXT",
            background_task=False,
            explicit_depth_request=False,
            code_or_architecture_intent=False,
            multi_source_strict_requirement=False,
            estimated_context_size=1,
            strict_structured_output=False,
        ).tier
        is ModelTier.STANDARD
    )
    assert (
        ModelTierPolicy.decide(
            route_kind="TEXT",
            background_task=False,
            explicit_depth_request=False,
            code_or_architecture_intent=True,
            multi_source_strict_requirement=False,
            estimated_context_size=1,
            strict_structured_output=False,
        ).tier
        is ModelTier.DEEP
    )


def test_canary_tier_bindings_do_not_change_non_canary_routes():
    plane = _plane()
    canary = _event()
    standard = plane.build_route_plan(canary, "hello")
    assert standard.provider_id == "apinebula_gemini/gemini-3-flash"
    assert standard.model_tier == "STANDARD"
    assert standard.request_max_retries == 0

    native = plane.build_route_plan(canary, "search the latest Gemini release")
    assert native.provider_id == "apinebula_gemini_native_search/gemini-3-flash"
    assert native.model_tier == "STANDARD"
    assert native.request_max_retries == 0
    assert native.allowed_tools == []

    background = _event()
    background.set_extra("background_task", True)
    fast = plane.build_route_plan(background, "summarize this")
    assert fast.provider_id == "apinebula_gemini/gemini-2.5-flash"
    assert fast.model_tier == "FAST"

    deep = plane.build_route_plan(canary, "analyze this code architecture")
    assert deep.provider_id == "apinebula_gemini/gemini-3.5-flash"
    assert deep.model_tier == "DEEP"

    external = _event("external")
    external_plan = plane.build_route_plan(external, "capability plugin")
    assert external_plan.provider_id == "legacy-fast"
    assert not {
        "list_capabilities",
        "search_capabilities",
        "explain_capability",
    } & set(external_plan.allowed_tools)


def test_delivery_commit_prevents_a_second_model_route():
    plane = _plane()
    event = _event()
    event.set_extra("delivery_committed", True)
    assert asyncio.run(plane.apply_route(event, "hello")) is None


@pytest.mark.asyncio
async def test_capability_index_is_detached_and_filters_records():
    context = _Context()
    previous_star = star_map.get("plugins.test_plugin.main")
    star_map["plugins.test_plugin.main"] = StarMetadata(
        name="test_plugin",
        module_path="plugins.test_plugin.main",
        star_cls=object(),
        activated=True,
    )
    handler = StarHandlerMetadata(
        event_type=EventType.AdapterMessageEvent,
        handler_full_name="plugins.test_plugin.main_handler",
        handler_name="handler",
        handler_module_path="plugins.test_plugin.main",
        handler=object(),
        event_filters=[],
        desc="Test handler",
    )
    star_handlers_registry.append(handler)
    try:
        await context.registry.register(
            "presentation.reply_renderer",
            lambda *_args: asyncio.sleep(0),
            source_plugin_id="test_plugin",
        )
        index = CapabilityIndex()
        records = await index.build(context)
        assert any(record.capability_type == "LLM_TOOL" for record in records)
        assert any(record.capability_type == "RENDERER" for record in records)
        assert index.list_capabilities(type="RENDERER")[0]["agent_visible"] is False
        assert any(
            item["capability_name"] == "search_catalog"
            for item in index.search_capabilities("catalog")
        )
        assert index.explain_capability("llm_tool:search_catalog")["available"] is True
        assert not any(hasattr(record, "handler") for record in records)
        result = index.list_capabilities(limit=1)[0]
        assert not any(
            callable(value) for value in result.values() if value is not None
        )
    finally:
        star_handlers_registry.remove(handler)
        if previous_star is None:
            star_map.pop("plugins.test_plugin.main", None)
        else:
            star_map["plugins.test_plugin.main"] = previous_star


@pytest.mark.asyncio
async def test_capability_discovery_rejects_non_canary_without_running_tools():
    plane = _plane()
    plane._capability_index = CapabilityIndex()
    plane.context = _Context()
    plane._capability_discovery_tools = []
    denied = await plane.run_capability_query(
        "list_capabilities", _event("external"), {}
    )
    assert denied == {"ok": False, "error": "CANARY_CAPABILITY_DISCOVERY_DENIED"}
