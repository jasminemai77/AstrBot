"""B2.4g2a contracts for raw/controlled OneBot transport separation.

Only the terminal HTTP/WebSocket callables are replaced in these tests.  The
adapter guard, dispatcher and internal sender remain real objects so that a
passing test demonstrates the static split rather than a mocked shortcut.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from astrbot.core.message.components import Node, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDeniedError,
    GlobalOutboundDenyPolicy,
)
from astrbot.core.pipeline.reply_dispatcher import PipelineReplyDispatcher
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_internal_sender import (
    AiocqhttpInternalReplySender,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
    AiocqhttpAdapter,
    _GuardedReverseWebsocket,
)


def _event(bot) -> AiocqhttpMessageEvent:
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
        PlatformMetadata(name="aiocqhttp", description="B2.4g2a", id="g2a"),
        "10001",
        bot,
    )


def _adapter(monkeypatch: pytest.MonkeyPatch) -> AiocqhttpAdapter:
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    instance = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    instance.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    instance._raw_onebot_api_call_action = AsyncMock(
        return_value={"status": "ok", "data": {"message_id": "g2a"}}
    )
    return instance


class _ControlledBot:
    def __init__(self, adapter: AiocqhttpAdapter):
        self.adapter = adapter
        self.public_calls = 0

    async def call_action(self, action: str, **params):
        self.public_calls += 1
        return await self.adapter._guarded_onebot_api_call_action(action, **params)


@pytest.mark.asyncio
async def test_internal_sender_uses_terminal_raw_callable_not_public_bot_api() -> None:
    """Pipeline mixed-chain dispatch uses only the injected terminal callable."""
    raw = AsyncMock(
        return_value={"status": "ok", "data": {"message_id": "raw-1"}}
    )
    bot = AsyncMock()
    bot.call_action.side_effect = AssertionError("public call_action was used")
    sender = AiocqhttpInternalReplySender(bot, raw)
    event = _event(bot)

    await sender.send_pipeline_reply(
        event, MessageChain([Node([Plain("forward")]), Plain("tail")])
    )

    assert [call.args[0] for call in raw.await_args_list] == [
        "send_private_forward_msg",
        "send_private_msg",
    ]
    bot.call_action.assert_not_awaited()


@pytest.mark.asyncio
async def test_pipeline_dispatch_does_not_enter_controlled_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dispatcher raw actions do not increment or invoke outbound guard."""
    adapter = _adapter(monkeypatch)
    controlled = AsyncMock(side_effect=AssertionError("controlled path used"))
    raw_sender = AiocqhttpInternalReplySender(_ControlledBot(adapter), adapter._raw_onebot_api_call_action)
    dispatcher = PipelineReplyDispatcher(lambda _event: raw_sender)
    event = _event(_ControlledBot(adapter))

    await dispatcher.send(event, MessageChain([Plain("answer")]))

    adapter._raw_onebot_api_call_action.assert_awaited_once()
    controlled.assert_not_awaited()
    assert adapter.global_outbound_deny_policy.snapshot().outbound_attempt_count == 0


@pytest.mark.asyncio
async def test_checked_flag_true_does_not_bypass_controlled_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale checked marker must not authorize a public transport call."""
    adapter = _adapter(monkeypatch)
    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._guarded_onebot_transport_call_action(
            adapter._raw_onebot_api_call_action,
            "send_private_msg",
            user_id=10001,
            message=[],
        )
    adapter._raw_onebot_api_call_action.assert_not_awaited()


@pytest.mark.asyncio
async def test_reverse_websocket_checked_flag_does_not_bypass_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reverse-WS public writes remain guarded even with a stale flag."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    policy = GlobalOutboundDenyPolicy()
    raw_send = AsyncMock()
    raw_close = AsyncMock()

    class Socket:
        async def send(self, payload):
            await raw_send(payload)

        async def close(self):
            await raw_close()

    guarded = _GuardedReverseWebsocket(Socket(), policy)
    with pytest.raises(GlobalOutboundDeniedError):
        await guarded.send(json.dumps({"action": "send_private_msg", "params": {}}))
    raw_send.assert_not_awaited()


@pytest.mark.asyncio
async def test_same_task_callback_cannot_borrow_pipeline_raw_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A callback using public API is denied while Pipeline raw reply proceeds."""
    adapter = _adapter(monkeypatch)
    bot = _ControlledBot(adapter)
    event = _event(bot)
    raw_sender = AiocqhttpInternalReplySender(bot, adapter._raw_onebot_api_call_action)
    dispatcher = PipelineReplyDispatcher(lambda _event: raw_sender)

    async def callback() -> None:
        with pytest.raises(GlobalOutboundDeniedError):
            await bot.call_action("send_private_msg", user_id=10001, message=[])

    await dispatcher.send(event, MessageChain([Plain("answer")]))
    await callback()
    adapter._raw_onebot_api_call_action.assert_awaited_once()
    assert bot.public_calls == 1


@pytest.mark.asyncio
async def test_child_task_callback_cannot_borrow_pipeline_raw_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child task spawned during a Pipeline reply has no raw authority."""
    adapter = _adapter(monkeypatch)
    bot = _ControlledBot(adapter)
    event = _event(bot)
    raw_sender = AiocqhttpInternalReplySender(bot, adapter._raw_onebot_api_call_action)
    dispatcher = PipelineReplyDispatcher(lambda _event: raw_sender)

    async def callback() -> None:
        with pytest.raises(GlobalOutboundDeniedError):
            await bot.call_action("send_private_msg", user_id=10001, message=[])

    await dispatcher.send(event, MessageChain([Plain("answer")]))
    child = asyncio.create_task(callback())
    await child
    adapter._raw_onebot_api_call_action.assert_awaited_once()


@pytest.mark.asyncio
async def test_task_group_callback_cannot_borrow_pipeline_raw_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TaskGroup children remain on the public controlled path."""
    adapter = _adapter(monkeypatch)
    bot = _ControlledBot(adapter)
    event = _event(bot)
    raw_sender = AiocqhttpInternalReplySender(bot, adapter._raw_onebot_api_call_action)
    dispatcher = PipelineReplyDispatcher(lambda _event: raw_sender)

    async def callback() -> None:
        with pytest.raises(GlobalOutboundDeniedError):
            await bot.call_action("send_private_msg", user_id=10001, message=[])

    await dispatcher.send(event, MessageChain([Plain("answer")]))
    async with asyncio.TaskGroup() as group:
        group.create_task(callback())
    adapter._raw_onebot_api_call_action.assert_awaited_once()


def test_event_does_not_expose_dispatcher_or_raw_transport() -> None:
    """Event objects must not be an authority discovery surface."""
    assert not hasattr(AiocqhttpMessageEvent, "reply_dispatcher")
    assert not hasattr(AiocqhttpMessageEvent, "_pipeline_reply_sender")
    assert not hasattr(AiocqhttpMessageEvent, "raw_transport")
