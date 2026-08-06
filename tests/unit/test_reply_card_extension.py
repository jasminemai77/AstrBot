from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Image, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.star.extension_points import ExtensionPointRegistry
from astrbot.core.star.presentation import LegacyResultAdapter
from data.plugins.astrbot_plugin_reply_card.main import ReplyCardPlugin
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _Event:
    def __init__(self, text: str) -> None:
        self.result = None
        self.extras: dict[str, object] = {}
        self.unified_msg_origin = "test:private:1"
        self.tracked: list[str] = []

    def chain_result(self, chain):
        return SimpleNamespace(chain=chain, result_content_type=None)

    def set_result(self, result):
        self.result = result

    def get_result(self):
        return self.result

    def set_extra(self, key, value):
        self.extras[key] = value

    def get_extra(self, key, default=None):
        return self.extras.get(key, default)

    def track_temporary_local_file(self, path):
        self.tracked.append(path)


class _ReplyCard:
    async def render(self, event):
        event.get_result().chain = [
            Image.fromFileSystem("C:/tmp/one.png"),
            Image.fromFileSystem("C:/tmp/two.png"),
            Image.fromFileSystem("C:/tmp/three.png"),
        ]


class _FailingReplyCard:
    async def render(self, _event):
        raise RuntimeError("renderer unavailable")


@pytest.mark.asyncio
async def test_native_presentation_uses_extension_and_normalizes_reply_card_mutation():
    registry = ExtensionPointRegistry()
    reply_card = _ReplyCard()
    await registry.register(
        "presentation.reply_renderer",
        reply_card.render,
        source_plugin_id="mai/astrbot_plugin_reply_card",
    )
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.context = SimpleNamespace(get_extension_point_registry=lambda: registry)
    event = _Event("result")
    chain = MessageChain([Plain("x" * 400)])

    await plugin._apply_native_reply_presentation(event, chain, None, {})

    assert event.get_result() is not None
    assert len(event.get_result().chain) == 3
    assert all(isinstance(component, Image) for component in event.get_result().chain)
    assert len(event.tracked) == 3


@pytest.mark.asyncio
async def test_native_presentation_keeps_plain_when_renderer_is_unavailable():
    registry = ExtensionPointRegistry()
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.context = SimpleNamespace(get_extension_point_registry=lambda: registry)
    event = _Event("result")
    chain = MessageChain([Plain("plain")])

    await plugin._apply_native_reply_presentation(event, chain, None, {})

    assert event.get_result().chain == [Plain("plain")]


@pytest.mark.asyncio
async def test_native_presentation_renderer_failure_keeps_plain_without_fallback_state():
    registry = ExtensionPointRegistry()
    await registry.register(
        "presentation.reply_renderer",
        _FailingReplyCard().render,
        source_plugin_id="mai/astrbot_plugin_reply_card",
    )
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    plugin.context = SimpleNamespace(get_extension_point_registry=lambda: registry)
    event = _Event("result")
    chain = MessageChain([Plain("plain")])

    await plugin._apply_native_reply_presentation(event, chain, None, {})

    assert event.get_result().chain == [Plain("plain")]
    assert "anysearch_fallback_attempt_count" not in event.extras


@pytest.mark.asyncio
async def test_reply_card_legacy_hook_mutation_is_adapted_without_list_chain_access():
    event = _Event("result")
    event.set_result(event.chain_result([Plain("long reply")]))
    card = ReplyCardPlugin.__new__(ReplyCardPlugin)
    card.enabled = True
    card.long_text_threshold = 1
    card.search_tool_names = {"semantic_router_search"}
    card.get_kv_data = _get_default_kv
    card.delete_kv_data = _delete_kv
    card.renderer = _Renderer()
    snapshot = LegacyResultAdapter.capture(event)

    returned = await card.render_reply_card(event)
    normalized = LegacyResultAdapter.normalize(
        event,
        snapshot,
        returned,
        source_plugin_id="mai/astrbot_plugin_reply_card",
    )

    assert len(normalized.presentation.chain.chain) == 3
    assert all(
        isinstance(component, Image)
        for component in normalized.presentation.chain.chain
    )


async def _get_default_kv(*_args, **_kwargs):
    return True


async def _delete_kv(*_args, **_kwargs):
    return None


class _Renderer:
    async def render(self, *_args, **_kwargs):
        return ["C:/tmp/one.png", "C:/tmp/two.png", "C:/tmp/three.png"]
