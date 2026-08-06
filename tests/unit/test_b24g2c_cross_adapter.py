"""B2.4g2c explicit cross-adapter Pipeline sender contracts."""

from types import SimpleNamespace

import pytest

from astrbot.core.pipeline.reply_dispatcher import (
    LegacyPipelineReplySender,
    PipelineReplySenderMode,
)
from astrbot.core.pipeline.scheduler import PipelineScheduler


@pytest.mark.asyncio
async def test_legacy_sender_delegates_to_public_event_send() -> None:
    calls = []

    class Event:
        async def send(self, chain):
            calls.append(chain)

    await LegacyPipelineReplySender().send_pipeline_reply(Event(), "chain")
    assert calls == ["chain"]


def test_legacy_sender_is_explicitly_marked() -> None:
    assert LegacyPipelineReplySender.mode is PipelineReplySenderMode.LEGACY_COMPATIBILITY


def test_unknown_adapter_fails_during_scheduler_construction() -> None:
    class Platform:
        def meta(self):
            return SimpleNamespace(id="unknown-1", name="unknown-adapter")

    class Manager:
        def get_insts(self):
            return [Platform()]

    context = SimpleNamespace(astrbot_config_id="unknown-1", reply_dispatcher=None)
    with pytest.raises(RuntimeError, match="sender mode is not registered"):
        PipelineScheduler(context, Manager())


def test_non_aiocqhttp_adapter_gets_legacy_sender_at_assembly() -> None:
    class Platform:
        def meta(self):
            return SimpleNamespace(id="discord-1", name="discord")

    class Manager:
        def get_insts(self):
            return [Platform()]

    context = SimpleNamespace(astrbot_config_id="discord-1", reply_dispatcher=None)
    scheduler = PipelineScheduler(context, Manager())
    sender = scheduler._reply_senders["discord-1"]
    assert isinstance(sender, LegacyPipelineReplySender)
    assert scheduler._reply_sender_modes["discord-1"] is PipelineReplySenderMode.LEGACY_COMPATIBILITY
