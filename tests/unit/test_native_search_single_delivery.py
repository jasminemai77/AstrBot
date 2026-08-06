import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import astrbot.api.message_components as Comp
import data.plugins.astrbot_plugin_semantic_router.main as semantic_router_module
from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.pipeline.result_decorate.stage import ResultDecorateStage
from astrbot.core.star.extension_points import ExtensionPointRegistry
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _Event:
    def __init__(self) -> None:
        self.extras: dict[str, object] = {}
        self.result = None
        self.send_count = 0
        self.bundle_claim_count = 0
        self.event_correlation_id = "event-single-delivery"
        self.unified_msg_origin = "test:private:1"

    def get_extra(self, key, default=None):
        return self.extras.get(key, default)

    def set_extra(self, key, value):
        self.extras[key] = value

    def get_result(self):
        return self.result

    def set_result(self, result):
        self.result = result

    def clear_result(self):
        self.result = None

    def chain_result(self, chain):
        return MessageEventResult(chain=list(chain))

    def reserve_visible_delivery(self):
        if self.get_extra("delivery_committed", False) or self.get_extra(
            "visible_delivery_in_progress", False
        ):
            return False
        self.set_extra("visible_delivery_in_progress", True)
        return True

    def release_visible_delivery(self):
        self.set_extra("visible_delivery_in_progress", False)

    def commit_visible_delivery(self):
        if self.get_extra("delivery_committed", False):
            return False
        self.set_extra("visible_delivery_in_progress", False)
        self.set_extra("delivery_committed", True)
        self.set_extra(
            "visible_send_count", int(self.get_extra("visible_send_count", 0)) + 1
        )
        return True

    def claim_visible_response_bundle(self):
        self.bundle_claim_count += 1
        if self.get_extra("agent_response_bundle_claimed", False):
            return False
        self.set_extra("agent_response_bundle_claimed", True)
        self.set_extra("agent_response_bundle_id", "bundle-one")
        return True

    def agent_delivery_scope(self, *_args, **_kwargs):
        class _Scope:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

        return _Scope()

    async def send(self, chain):
        self.send_count += 1
        self.sent_chain = chain

    def stop_event(self):
        self.stopped = True


@pytest.mark.asyncio
async def test_native_delivery_merges_sources_and_commits_once(monkeypatch):
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    event = _Event()
    event.result = SimpleNamespace(
        chain=[
            Comp.Image.fromFileSystem("C:/tmp/card-1.png"),
            Comp.Image.fromFileSystem("C:/tmp/card-2.png"),
        ]
    )
    event.set_extra(
        "reply_card.search_sources",
        [{"title": "Official", "url": "https://example.test/source"}],
    )
    control = {"state": "CLAIMED", "generation": "g1"}

    async def _present(*_args):
        return None

    plugin._apply_native_reply_presentation = _present
    plugin._native_search_anysearch_fallback = AsyncMock()
    provider = SimpleNamespace(
        get_model=lambda: "gemini",
        text_chat=lambda **_kwargs: asyncio.sleep(
            0,
            result=SimpleNamespace(
                result_chain=MessageChain(event.result.chain),
                completion_text="reply",
                raw_completion=SimpleNamespace(candidates=[]),
            ),
        ),
    )
    plugin.context = SimpleNamespace(get_provider_by_id=lambda _provider_id: provider)
    plugin.config = {"internal_canary_native_search_provider": "native"}
    event.set_extra("standard_pipeline_suppressed", True)
    traces: list[str] = []
    monkeypatch.setattr(
        semantic_router_module,
        "native_search_trace",
        lambda stage, *_args, **_kwargs: traces.append(stage),
    )

    await plugin._execute_claimed_native_search(event, "query", control)

    assert event.send_count == 1
    assert event.bundle_claim_count == 1
    assert event.get_extra("delivery_committed") is True
    assert event.get_extra("visible_send_count") == 1
    assert event.result is None
    assert len(event.sent_chain.chain) == 3
    assert isinstance(event.sent_chain.chain[-1], Comp.Plain)
    assert "https://example.test/source" in event.sent_chain.chain[-1].text
    assert control["state"] == "COMPLETED"
    assert event.get_extra("native_search_terminal_committed") is True
    assert event.get_extra("standard_pipeline_suppressed") is True
    plugin._native_search_anysearch_fallback.assert_not_awaited()
    assert traces.count("NATIVE_TERMINAL") == 1

    with pytest.raises(RuntimeError, match="POST_TERMINAL_SECOND_BIND_REJECTED"):
        await plugin._execute_claimed_native_search(event, "query", control)
    assert event.send_count == 1
    assert event.bundle_claim_count == 1
    assert event.get_extra("visible_send_count") == 1
    assert traces.count("POST_TERMINAL_SEND_REJECTED") == 1
    assert traces.count("NATIVE_TERMINAL") == 1


@pytest.mark.asyncio
async def test_terminal_native_result_is_not_consumed_by_decorate_or_respond():
    event = _Event()
    event.set_result(event.chain_result([Comp.Plain("already delivered")]))
    event.set_extra("native_search_terminal_committed", True)
    event.set_extra("visible_send_count", 1)

    decorate = ResultDecorateStage.__new__(ResultDecorateStage)
    async for _ in decorate.process(event):
        pass

    assert event.get_result() is None

    event.set_result(event.chain_result([Comp.Plain("must not send")]))
    event.set_extra("native_search_terminal_committed", False)
    event.set_extra("native_search_control", {"state": "CONSUMED"})
    respond = RespondStage.__new__(RespondStage)
    await respond._send_terminal_chain(
        event,
        event.get_result(),
        segment_index=None,
        segment_count=None,
    )

    assert event.send_count == 0
    assert event.get_result() is None
    assert event.get_extra("visible_send_count") == 1


class _FailingReplyCard:
    async def render(self, _event):
        raise RuntimeError("renderer unavailable")


@pytest.mark.asyncio
async def test_renderer_plain_fallback_is_one_committed_delivery():
    registry = ExtensionPointRegistry()
    await registry.register(
        "presentation.reply_renderer",
        _FailingReplyCard().render,
        source_plugin_id="test/reply-card",
    )
    plugin = SemanticRouterPlugin.__new__(SemanticRouterPlugin)
    event = _Event()
    provider = SimpleNamespace(
        get_model=lambda: "gemini",
        text_chat=lambda **_kwargs: asyncio.sleep(
            0,
            result=SimpleNamespace(
                result_chain=MessageChain([Comp.Plain("plain fallback")]),
                completion_text="plain fallback",
                raw_completion=SimpleNamespace(candidates=[]),
            ),
        ),
    )
    plugin.context = SimpleNamespace(
        get_provider_by_id=lambda _provider_id: provider,
        get_extension_point_registry=lambda: registry,
    )
    plugin.config = {"internal_canary_native_search_provider": "native"}
    plugin._native_search_anysearch_fallback = AsyncMock()
    control = {"state": "CLAIMED", "generation": "g1"}

    await plugin._execute_claimed_native_search(event, "query", control)

    assert event.send_count == 1
    assert event.bundle_claim_count == 1
    assert event.get_extra("delivery_committed") is True
    assert event.get_extra("visible_send_count") == 1
    assert isinstance(event.sent_chain.chain[0], Comp.Plain)
    assert event.sent_chain.chain[0].text == "plain fallback"
    assert event.get_result() is None
    plugin._native_search_anysearch_fallback.assert_not_awaited()
