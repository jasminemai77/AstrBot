"""Gate 3B3 RespondStage streaming integration tests in SHADOW mode."""

from __future__ import annotations

import pytest

from astrbot.core.agent.claim_context import (
    ClaimContext,
    CompletionDecisionSnapshot,
    RunIdentitySnapshot,
)
from astrbot.core.agent.stream_delivery import StreamLifecycleStatus
from astrbot.core.message.components import Image, Plain
from astrbot.core.message.message_event_result import (
    MessageChain,
    MessageEventResult,
    ResultContentType,
)
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata


class _Event(AstrMessageEvent):
    """Test event that records disallowed real outbound calls."""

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
        self.streaming_calls = 0

    async def send_streaming(self, generator, use_fallback: bool = False) -> None:
        self.streaming_calls += 1
        await super().send_streaming(generator, use_fallback)


def _stage() -> RespondStage:
    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    return stage


def _publish(event: _Event) -> None:
    identity = RunIdentitySnapshot("trace", "run", "runtime", "binding")
    _, sequence = event.start_agent_claim_binding(identity)
    event.publish_agent_claim_context(
        ClaimContext(
            1,
            identity,
            CompletionDecisionSnapshot("SATISFIED", "safe", ""),
            False,
            ("text",),
            (),
            sequence,
        )
    )


@pytest.mark.asyncio
async def test_bound_stream_is_consumed_by_shadow_boundary_without_real_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _Event()
    _publish(event)

    async def stream():
        yield MessageChain(chain=[Plain("one")])
        yield MessageChain(chain=[Plain("two")])

    async def no_hook(*_args, **_kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hook)
    event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(stream())
    )
    await _stage().process(event)

    assert event.streaming_calls == 0
    ledger = event.get_stream_delivery_ledger()
    assert len(ledger.lifecycle) == 1
    assert set(ledger.lifecycle.values()) == {StreamLifecycleStatus.COMPLETED}
    assert len(next(iter(ledger._confirmed.values()))) == 2


def test_image_chunk_without_stable_identity_is_explicitly_out_of_scope() -> None:
    event = _Event()
    _publish(event)

    request = event.build_stream_chunk_delivery_request(
        MessageChain(chain=[Image("https://example.invalid/image?token=secret")]), 0
    )

    assert request is not None
    assert request.unsupported is True
    assert "token=secret" not in repr(request.components)
