"""Gate 3B2 RespondStage integration tests without external delivery."""

from __future__ import annotations

import pytest

from astrbot.core.agent.claim_context import (
    ClaimContext,
    CompletionDecisionSnapshot,
    RunIdentitySnapshot,
)
from astrbot.core.agent.evidence_store import AgentEvidenceStore
from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata


class _Event(AstrMessageEvent):
    """Test event that records any prohibited real-send path."""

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
        self.streaming_calls = 0

    async def send(self, message: MessageChain) -> None:
        self.send_calls += 1
        await super().send(message)

    async def send_streaming(self, generator, use_fallback: bool = False) -> None:
        self.streaming_calls += 1
        await super().send_streaming(generator, use_fallback)


def _stage() -> RespondStage:
    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    return stage


def _publish(event: _Event) -> None:
    identity = RunIdentitySnapshot("trace", "run", "runtime", "binding")
    _, sequence = event.start_agent_claim_binding(identity)
    event.publish_agent_claim_context(
        ClaimContext(
            schema_version=1,
            identity=identity,
            completion=CompletionDecisionSnapshot("SATISFIED", "safe", ""),
            tool_required=False,
            input_modalities=("text",),
            image_input_ids=(),
            created_sequence=sequence,
        )
    )


@pytest.mark.asyncio
async def test_bound_agent_terminal_response_keeps_the_normal_send_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _Event()
    _publish(event)
    event.set_result(MessageEventResult(chain=[Plain("answer")]))

    async def no_hook(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hook)
    await _stage().process(event)

    assert event.send_calls == 1
    assert event.streaming_calls == 0
    assert len(event.get_agent_delivery_observations()) == 1


@pytest.mark.asyncio
async def test_online_debug_does_not_change_the_normal_terminal_send_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Online-debug mode keeps the same normal passive-reply path."""

    monkeypatch.setenv("ASTRBOT_ONLINE_DEBUG_PRODUCTION", "1")
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    monkeypatch.setattr(
        "astrbot.core.agent.evidence_store.get_agent_evidence_store",
        lambda: store,
    )
    event = _Event()
    _publish(event)
    event.set_result(MessageEventResult(chain=[Plain("answer")]))

    async def no_hook(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hook)
    await _stage().process(event)

    assert event.send_calls == 1
    assert event.streaming_calls == 0


@pytest.mark.asyncio
async def test_unbound_non_agent_response_keeps_legacy_nonstream_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _Event()
    event.set_result(MessageEventResult(chain=[Plain("answer")]))

    async def no_hook(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hook)
    await _stage().process(event)

    assert event.send_calls == 1
    assert event.streaming_calls == 0
