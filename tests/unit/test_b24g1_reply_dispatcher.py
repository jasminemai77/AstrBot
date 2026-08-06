"""Red contracts for the Pipeline-owned reply dispatcher slice.

These tests intentionally describe the target architecture before production
implementation exists.  Network I/O is replaced only at the SDK boundary;
dispatcher ownership and chain expansion remain real.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

from astrbot.core.message.components import Node, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)


def _target_dispatcher_type():
    """Return the target dispatcher class, producing a useful red failure."""
    try:
        from astrbot.core.pipeline.reply_dispatcher import PipelineReplyDispatcher
    except ImportError as exc:  # target module is intentionally not present yet
        pytest.fail(f"Pipeline-owned ReplyDispatcher is missing: {exc}")
    return PipelineReplyDispatcher


def _target_sender_type():
    """Return the target aiocqhttp internal sender class."""
    try:
        from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_internal_sender import (
            AiocqhttpInternalReplySender,
        )
    except ImportError as exc:
        pytest.fail(f"aiocqhttp InternalReplySender is missing: {exc}")
    return AiocqhttpInternalReplySender


def _message_event(bot) -> AiocqhttpMessageEvent:
    message = AstrBotMessage()
    message.type = MessageType.FRIEND_MESSAGE
    message.self_id = "bot"
    message.session_id = "10001"
    message.sender = MessageMember(user_id="10001", nickname="user")
    message.message = [Plain("question")]
    message.message_str = "question"
    message.raw_message = None
    return AiocqhttpMessageEvent(
        "question",
        message,
        PlatformMetadata(name="aiocqhttp", description="B2.4g1", id="b24g1"),
        "10001",
        bot,
    )


def test_dispatcher_is_pipeline_owned_and_not_event_owned() -> None:
    """The dispatcher is an explicit Pipeline service, never an Event API."""
    dispatcher_type = _target_dispatcher_type()
    assert callable(getattr(dispatcher_type, "send", None))
    assert not hasattr(AiocqhttpMessageEvent, "_send_pipeline_response")
    assert not hasattr(AiocqhttpMessageEvent, "_send_pipeline_streaming")

    assert "platform_manager" in inspect.signature(PipelineScheduler).parameters


def test_respond_stage_has_no_public_event_send_path() -> None:
    """All ordinary RespondStage sends route through an explicit dispatcher."""
    source = inspect.getsource(RespondStage)
    assert "reply_dispatcher" in source or "dispatcher" in source
    assert "event.send(" not in source
    assert "event.send_streaming(" not in source


@pytest.mark.asyncio
async def test_internal_sender_expands_mixed_node_plain_without_public_send() -> None:
    """A mixed Node + Plain reply yields two raw SDK actions and no public send."""
    sender_type = _target_sender_type()
    calls: list[tuple[str, dict]] = []

    class Bot:
        async def call_action(self, action: str, **params):
            calls.append((action, params))
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

        async def send_private_msg(self, **params):
            calls.append(("send_private_msg", params))
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

    bot = Bot()
    event = _message_event(bot)
    event.send = lambda *_args, **_kwargs: pytest.fail("public event.send was called")

    sender = sender_type(bot, bot.call_action)
    await sender.send_pipeline_reply(event, MessageChain([Node([Plain("n")]), Plain("p")]))

    assert [action for action, _ in calls] == [
        "send_private_forward_msg",
        "send_private_msg",
    ]


@pytest.mark.asyncio
async def test_dispatcher_repeated_and_concurrent_invocations_are_independent() -> None:
    """Repeated and concurrent logical replies each expand exactly once."""
    dispatcher_type = _target_dispatcher_type()
    sender_type = _target_sender_type()
    calls: list[str] = []

    class Bot:
        async def call_action(self, action: str, **_params):
            calls.append(action)
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

        async def send_private_msg(self, **_params):
            calls.append("send_private_msg")
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

    bot = Bot()
    sender = sender_type(bot, bot.call_action)
    dispatcher = dispatcher_type(lambda _event: sender)
    event_a = _message_event(bot)
    event_b = _message_event(bot)
    await asyncio.gather(
        dispatcher.send(event_a, MessageChain([Plain("a")])),
        dispatcher.send(event_b, MessageChain([Plain("b")])),
    )
    await dispatcher.send(event_a, MessageChain([Plain("again")]))
    assert calls.count("send_private_msg") == 3


@pytest.mark.asyncio
async def test_pipeline_streaming_never_calls_public_event_or_adapter_send() -> None:
    """Streaming fallback uses dispatcher sender for every emitted segment."""
    sender_type = _target_sender_type()
    calls: list[str] = []

    class Bot:
        async def send_private_msg(self, **_params):
            calls.append("send_private_msg")
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

        async def call_action(self, action: str, **_params):
            calls.append(action)
            return {"status": "ok", "data": {"message_id": str(len(calls))}}

    bot = Bot()
    event = _message_event(bot)
    event.send = lambda *_args, **_kwargs: pytest.fail("public event.send was called")
    event.send_streaming = lambda *_args, **_kwargs: pytest.fail(
        "public event.send_streaming was called"
    )
    sender = sender_type(bot, bot.call_action)
    stream = _stream([MessageChain([Plain("hello")]), MessageChain([Node([Plain("n")])])])
    await sender.send_pipeline_streaming(event, stream, use_fallback=True)
    assert calls == ["send_private_msg", "send_private_forward_msg"]


async def _stream(chunks):
    for chunk in chunks:
        yield chunk


def test_callback_cannot_discover_dispatcher_from_event() -> None:
    """Callbacks receiving only Event cannot obtain a Pipeline dispatcher."""
    event = SimpleNamespace()
    assert not hasattr(event, "reply_dispatcher")
    assert not hasattr(AiocqhttpMessageEvent, "reply_dispatcher")
