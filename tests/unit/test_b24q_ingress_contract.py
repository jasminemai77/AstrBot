"""B2.4q ingress contract across EventBus, PipelineScheduler, and RespondStage."""

from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest

from astrbot.core.event_bus import EventBus
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.pipeline.reply_dispatcher import PipelineReplyDispatcher
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata


class _IngressEvent(AstrMessageEvent):
    """Concrete event carrying one ordinary result through the real ingress."""

    def __init__(self) -> None:
        message = AstrBotMessage()
        message.type = MessageType.FRIEND_MESSAGE
        message.self_id = "bot"
        message.session_id = "session"
        message.message_id = "input"
        message.sender = MessageMember(user_id="user", nickname="User")
        message.message = [Plain("input")]
        message.message_str = "input"
        message.raw_message = None
        super().__init__(
            "input",
            message,
            PlatformMetadata(name="test", description="test", id="test"),
            "session",
        )
        self.send_calls = 0
        self.sent_chains: list[MessageChain] = []

    async def send(self, message: MessageChain) -> None:
        """Record the adapter boundary without performing network I/O."""

        self.send_calls += 1
        self.sent_chains.append(message)


class _ConfigManager:
    """Resolve every test event to the scheduler under test."""

    def get_conf_info(self, _origin: str) -> dict[str, str]:
        """Return the configured pipeline identifier."""

        return {"id": "ingress-test", "name": "Ingress Test"}


async def _no_hook(*_args, **_kwargs) -> bool:
    """Disable plugin hooks so this test remains focused on core ingress."""

    return False


def _scheduler() -> PipelineScheduler:
    """Build a real scheduler with one real RespondStage and a local sender."""

    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]

    class _Sender:
        async def send_pipeline_reply(self, event, chain):
            await event.send(chain)

        async def send_pipeline_streaming(self, event, generator, use_fallback=False):
            await event.send_streaming(generator, use_fallback=use_fallback)

    stage.reply_dispatcher = PipelineReplyDispatcher(lambda _event: _Sender())

    scheduler = PipelineScheduler.__new__(PipelineScheduler)
    scheduler.stages = [stage]
    return scheduler


@pytest.mark.asyncio
async def test_eventbus_to_scheduler_to_respond_stage_sends_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A queued concrete event reaches RespondStage and emits one reply."""

    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)
    event = _IngressEvent()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))

    scheduler = _scheduler()
    queue: asyncio.Queue[_IngressEvent] = asyncio.Queue()
    bus = EventBus(queue, {"ingress-test": scheduler}, _ConfigManager())
    await queue.put(event)

    dispatch_task = asyncio.create_task(bus.dispatch())
    try:
        for _ in range(100):
            if event.send_calls:
                break
            await asyncio.sleep(0.01)
    finally:
        dispatch_task.cancel()
        with suppress(asyncio.CancelledError):
            await dispatch_task

    assert event.send_calls == 1
    assert event.sent_chains[0].chain == [Plain("answer")]
    assert event.get_result() is None
