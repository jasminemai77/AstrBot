"""B2.4b coverage for invocation-scoped ordinary reply authority."""

from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import pytest

from astrbot.core.message.components import File, Node, Nodes, Plain
from astrbot.core.message.message_event_result import MessageEventResult
from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDeniedError,
    GlobalOutboundDenyPolicy,
)
from astrbot.core.pipeline.reply_dispatcher import PipelineReplyDispatcher
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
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
)


class _Bot:
    def __init__(self, adapter: AiocqhttpAdapter, *, child_send: bool = False) -> None:
        self.adapter = adapter
        self.child_send = child_send

    async def send_private_msg(self, **params):
        if self.child_send:

            async def child():
                return await self.adapter._guarded_onebot_api_call_action(
                    "send_private_msg", **params
                )

            task = asyncio.create_task(child())
            return await task
        return await self.adapter._guarded_onebot_api_call_action(
            "send_private_msg", **params
        )

    async def call_action(self, action: str, **params):
        return await self.adapter._guarded_onebot_api_call_action(action, **params)

    async def send_group_msg(self, **params):
        return await self.adapter._guarded_onebot_api_call_action(
            "send_group_msg", **params
        )


def _adapter(monkeypatch: pytest.MonkeyPatch) -> AiocqhttpAdapter:
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock(
        return_value={"status": "ok", "data": {"message_id": "b24b"}}
    )
    return adapter


def _event(
    adapter: AiocqhttpAdapter, *, child_send: bool = False
) -> AiocqhttpMessageEvent:
    message = AstrBotMessage()
    message.type = MessageType.FRIEND_MESSAGE
    message.self_id = "bot"
    message.session_id = "10001"
    message.message_id = uuid.uuid4().hex
    message.sender = MessageMember(user_id="10001", nickname="user")
    message.message = [Plain("question")]
    message.message_str = "question"
    message.raw_message = None
    return AiocqhttpMessageEvent(
        "question",
        message,
        PlatformMetadata(name="aiocqhttp", description="B2.4b", id="b24b"),
        "10001",
        _Bot(adapter, child_send=child_send),  # type: ignore[arg-type]
    )


def _stage() -> RespondStage:
    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    stage.reply_dispatcher = PipelineReplyDispatcher(
        lambda event: AiocqhttpInternalReplySender(
            event.bot, event.bot.adapter._raw_onebot_api_call_action
        )
    )
    return stage


async def _no_hook(*_args, **_kwargs) -> bool:
    return False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "chain, expected_actions",
    [
        (
            [Node([Plain("forward")]), Plain("tail")],
            ["send_private_forward_msg", "send_private_msg"],
        ),
        (
            [Plain("head"), Node([Plain("forward")])],
            ["send_private_msg", "send_private_forward_msg"],
        ),
        (
            [Nodes([Node([Plain("forward")])]), Plain("tail")],
            ["send_private_forward_msg", "send_private_msg"],
        ),
        (
            [File("report.txt", url="https://example.com/report.txt"), Plain("tail")],
            ["send_private_msg", "send_private_msg"],
        ),
    ],
)
async def test_one_send_invocation_allows_all_legal_actions(
    monkeypatch: pytest.MonkeyPatch, chain, expected_actions
) -> None:
    """A single RespondStage invocation may issue multiple legal adapter actions."""
    adapter = _adapter(monkeypatch)
    event = _event(adapter)
    event.set_result(MessageEventResult(chain=chain))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)
    monkeypatch.setattr(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event.asyncio.sleep",
        AsyncMock(),
    )

    await _stage().process(event)

    assert [
        call.args[0] for call in adapter._raw_onebot_api_call_action.await_args_list
    ] == expected_actions
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_marker_does_not_leak_to_second_invocation_or_direct_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invocation cleanup leaves later sends subject to the ordinary guard."""
    adapter = _adapter(monkeypatch)
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)
    first = _event(adapter)
    first.set_result(MessageEventResult(chain=[Plain("first")]))
    second = _event(adapter)
    second.set_result(MessageEventResult(chain=[Plain("second")]))
    await _stage().process(first)
    await _stage().process(second)

    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._guarded_onebot_api_call_action(
            "send_private_msg", user_id=1, message=[]
        )
    assert adapter._raw_onebot_api_call_action.await_count == 2


@pytest.mark.asyncio
async def test_child_task_cannot_use_parent_invocation_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A child task spawned during send remains denied by owner-task isolation."""
    adapter = _adapter(monkeypatch)
    event = _event(adapter, child_send=True)
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    adapter._raw_onebot_api_call_action.assert_awaited_once()


@pytest.mark.asyncio
async def test_concurrent_invocations_keep_authority_task_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent current-request replies each retain their own invocation."""
    adapter_a = _adapter(monkeypatch)
    adapter_b = _adapter(monkeypatch)
    event_a = _event(adapter_a)
    event_b = _event(adapter_b)
    event_a.set_result(MessageEventResult(chain=[Plain("a")]))
    event_b.set_result(MessageEventResult(chain=[Plain("b")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await asyncio.gather(_stage().process(event_a), _stage().process(event_b))

    adapter_a._raw_onebot_api_call_action.assert_awaited_once()
    adapter_b._raw_onebot_api_call_action.assert_awaited_once()
