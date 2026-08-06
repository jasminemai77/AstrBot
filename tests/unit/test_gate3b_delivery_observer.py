"""Focused tests for the event-local Gate 3B shadow delivery observer."""

import asyncio

import pytest

from astrbot.core.agent.claim_context import (
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliverySurface,
    ObserverStatus,
    RunIdentitySnapshot,
)
from astrbot.core.message.components import Plain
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
    async def send(self, message: MessageChain) -> None:
        await super().send(message)


@pytest.fixture
def event() -> _Event:
    message = AstrBotMessage()
    message.type = MessageType.FRIEND_MESSAGE
    message.self_id = "bot"
    message.session_id = "session"
    message.message_id = "message"
    message.sender = MessageMember(user_id="user", nickname="User")
    message.message = [Plain("input")]
    message.message_str = "input"
    message.raw_message = None
    return _Event(
        "input",
        message,
        PlatformMetadata(name="test", description="test", id="test"),
        "session",
    )


def _identity(suffix: str = "1") -> RunIdentitySnapshot:
    return RunIdentitySnapshot(
        f"trace-{suffix}",
        f"run-{suffix}",
        f"runtime-{suffix}",
        f"binding-{suffix}",
    )


def _publish(event: _Event, identity: RunIdentitySnapshot | None = None) -> None:
    identity = identity or _identity()
    binding, sequence = event.start_agent_claim_binding(identity)
    event.publish_agent_claim_context(
        ClaimContext(
            schema_version=1,
            identity=identity,
            completion=CompletionDecisionSnapshot(
                "SATISFIED",
                "RUN_LEVEL_EVIDENCE_SUFFICIENT",
                "",
            ),
            tool_required=False,
            input_modalities=("text",),
            image_input_ids=(),
            created_sequence=sequence,
        )
    )


@pytest.mark.parametrize("surface", list(DeliverySurface))
def test_all_surfaces_are_append_only_and_have_unique_candidate_ids(
    event: _Event, surface: DeliverySurface
) -> None:
    event.observe_agent_delivery(surface, "redacted payload")
    event.observe_agent_delivery(surface, "redacted payload")
    records = event.get_agent_delivery_observations()

    assert records[-1].surface is surface
    assert records[-1].candidate_id != records[-2].candidate_id
    assert len(records[-1].payload_digest) == 64
    assert "redacted payload" not in repr(records[-1])


def test_missing_context_is_pre_completion_and_does_not_change_payload(
    event: _Event,
) -> None:
    chain = MessageChain().message("unchanged")
    before = chain.get_plain_text()
    record = event.observe_agent_delivery(DeliverySurface.TERMINAL_RESPONSE, chain)

    assert record.completion_published is False
    assert record.completion_phase == "pre_completion"
    assert record.observer_status is ObserverStatus.CONTEXT_MISSING
    assert chain.get_plain_text() == before


def test_published_matching_context_is_post_completion(event: _Event) -> None:
    _publish(event)
    record = event.observe_agent_delivery(
        DeliverySurface.TERMINAL_RESPONSE,
        MessageChain().message("answer"),
        claim_type=ClaimType.SAFE_NON_EXECUTIONAL,
    )

    assert record.identity_complete is True
    assert record.identity_matches is True
    assert record.completion_published is True
    assert record.completion_phase == "post_completion"
    assert record.event_binding_id


def test_new_generation_rejects_old_context(event: _Event) -> None:
    identity = _identity()
    binding, sequence = event.start_agent_claim_binding(identity)
    old_context = ClaimContext(
        schema_version=1,
        identity=identity,
        completion=CompletionDecisionSnapshot("SATISFIED", "reason", ""),
        tool_required=False,
        input_modalities=(),
        image_input_ids=(),
        created_sequence=sequence,
    )
    event.publish_agent_claim_context(old_context)
    event.start_agent_claim_binding(_identity("2"))
    with pytest.raises(ValueError, match="rejected"):
        event.publish_agent_claim_context(old_context)
    record = event.observe_agent_delivery(
        DeliverySurface.STREAMING_DELTA, "delta"
    )

    assert record.completion_published is False
    assert record.observer_status is ObserverStatus.CONTEXT_MISSING


@pytest.mark.parametrize(
    ("scenario", "surface"),
    [
        ("normal response", DeliverySurface.TERMINAL_RESPONSE),
        ("segmented response", DeliverySurface.TERMINAL_RESPONSE),
        ("streaming delta", DeliverySurface.STREAMING_DELTA),
        ("direct tool delivery", DeliverySurface.DIRECT_TOOL_DELIVERY),
        ("background notification", DeliverySurface.BACKGROUND_NOTIFICATION),
        ("error fallback", DeliverySurface.ERROR_FALLBACK),
        ("live tts", DeliverySurface.LIVE_TTS_OUTPUT),
    ],
)
def test_delivery_scenarios_preserve_payload(
    event: _Event, scenario: str, surface: DeliverySurface
) -> None:
    chain = MessageChain().message(scenario)
    before = chain.get_plain_text()
    event.observe_agent_delivery(
        surface,
        chain,
        inherit_context=surface is not DeliverySurface.BACKGROUND_NOTIFICATION,
    )
    assert event.get_agent_delivery_observations()[-1].surface is surface
    assert chain.get_plain_text() == before


def test_foreign_context_is_observed_as_identity_mismatch(event: _Event) -> None:
    identity = _identity()
    binding, sequence = event.start_agent_claim_binding(identity)
    event.set_extra(
        "agent_claim_context_v1",
        ClaimContext(
            schema_version=1,
            identity=_identity("foreign"),
            completion=CompletionDecisionSnapshot("SATISFIED", "reason", ""),
            tool_required=False,
            input_modalities=(),
            image_input_ids=(),
            created_sequence=sequence,
        ),
    )
    record = event.observe_agent_delivery(
        DeliverySurface.TERMINAL_RESPONSE, "foreign"
    )
    assert record.observer_status is ObserverStatus.IDENTITY_MISMATCH
    assert record.identity_matches is False


def test_current_event_trace_mismatch_rejects_context(event: _Event) -> None:
    identity = _identity()
    event.set_extra("agent_trace_id", "foreign-trace")
    event.start_agent_claim_binding(identity)
    with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
        event.publish_agent_claim_context(
            ClaimContext(
                schema_version=1,
                identity=identity,
                completion=CompletionDecisionSnapshot("SATISFIED", "reason", ""),
                tool_required=False,
                input_modalities=(),
                image_input_ids=(),
                created_sequence=1,
            )
        )


def test_two_concurrent_runs_do_not_share_context(event: _Event) -> None:
    other = _Event(
        event.message_str,
        event.message_obj,
        event.platform_meta,
        "other-session",
    )
    _publish(event, _identity("a"))
    _publish(other, _identity("b"))

    first = event.observe_agent_delivery(DeliverySurface.TERMINAL_RESPONSE, "a")
    second = other.observe_agent_delivery(DeliverySurface.TERMINAL_RESPONSE, "b")
    assert first.event_binding_id != second.event_binding_id
    assert first.identity_matches and second.identity_matches


def test_background_notification_does_not_inherit_foreground_truth(
    event: _Event,
) -> None:
    _publish(event)
    record = event.observe_agent_delivery(
        DeliverySurface.BACKGROUND_NOTIFICATION,
        "job finished",
        inherit_context=False,
    )
    assert record.completion_published is False
    assert record.completion_phase == "pre_completion"


@pytest.mark.asyncio
async def test_observer_does_not_change_send_count_or_payload(event: _Event) -> None:
    chain = MessageChain().message("same payload")
    with event.agent_delivery_scope(DeliverySurface.DIRECT_TOOL_DELIVERY):
        await event.send(chain)

    assert event._send_oper_count == 1
    assert chain.get_plain_text() == "same payload"
    records = event.get_agent_delivery_observations()
    assert len(records) == 1
    assert records[0].surface is DeliverySurface.DIRECT_TOOL_DELIVERY


@pytest.mark.asyncio
async def test_streaming_observer_does_not_change_chunks_or_call_count(
    event: _Event,
) -> None:
    chunks = [MessageChain().message("a"), MessageChain().message("b")]

    async def generator():
        for chunk in chunks:
            await asyncio.sleep(0)
            yield chunk

    with event.agent_delivery_scope(DeliverySurface.STREAMING_DELTA):
        await event.send_streaming(generator())
    assert event._send_oper_count == 1
    assert len(event.get_agent_delivery_observations()) == 1
    assert (
        event.get_agent_delivery_observations()[0].surface
        is DeliverySurface.STREAMING_DELTA
    )


@pytest.mark.asyncio
async def test_unclassified_send_records_exactly_one_observation(event: _Event) -> None:
    await event.send(MessageChain().message("plain"))

    records = event.get_agent_delivery_observations()
    assert len(records) == 1
    assert records[0].surface is DeliverySurface.UNCLASSIFIED_AGENT_DELIVERY


@pytest.mark.asyncio
async def test_classification_token_does_not_leak_to_next_send(event: _Event) -> None:
    with event.agent_delivery_scope(DeliverySurface.ERROR_FALLBACK):
        await event.send(MessageChain().message("error"))
    await event.send(MessageChain().message("next"))

    assert [record.surface for record in event.get_agent_delivery_observations()] == [
        DeliverySurface.ERROR_FALLBACK,
        DeliverySurface.UNCLASSIFIED_AGENT_DELIVERY,
    ]


@pytest.mark.asyncio
async def test_concurrent_tasks_and_events_do_not_share_classification(
    event: _Event,
) -> None:
    other = _Event(
        event.message_str,
        event.message_obj,
        event.platform_meta,
        "other-session",
    )

    async def classified_send(
        target: _Event, surface: DeliverySurface, text: str
    ) -> None:
        with target.agent_delivery_scope(surface):
            await asyncio.sleep(0)
            await target.send(MessageChain().message(text))

    await asyncio.gather(
        classified_send(event, DeliverySurface.TERMINAL_RESPONSE, "one"),
        classified_send(event, DeliverySurface.DIRECT_TOOL_DELIVERY, "two"),
        classified_send(other, DeliverySurface.ERROR_FALLBACK, "three"),
    )

    assert {record.surface for record in event.get_agent_delivery_observations()} == {
        DeliverySurface.TERMINAL_RESPONSE,
        DeliverySurface.DIRECT_TOOL_DELIVERY,
    }
    assert [record.surface for record in other.get_agent_delivery_observations()] == [
        DeliverySurface.ERROR_FALLBACK
    ]


@pytest.mark.asyncio
async def test_classification_scope_resets_after_exception(event: _Event) -> None:
    with pytest.raises(RuntimeError, match="scope"):
        with event.agent_delivery_scope(DeliverySurface.TERMINAL_RESPONSE):
            raise RuntimeError("scope")

    await event.send(MessageChain().message("after"))
    assert (
        event.get_agent_delivery_observations()[0].surface
        is DeliverySurface.UNCLASSIFIED_AGENT_DELIVERY
    )


@pytest.mark.asyncio
async def test_observer_failure_does_not_block_send_bookkeeping(
    event: _Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = MessageChain().message("unchanged")

    def fail_observer(*args, **kwargs):
        raise RuntimeError("observer")

    monkeypatch.setattr(event, "observe_agent_delivery", fail_observer)
    await event.send(chain)

    assert event._send_oper_count == 1
    assert chain.get_plain_text() == "unchanged"


@pytest.mark.asyncio
async def test_adapter_failure_is_not_swallowed(event: _Event) -> None:
    class _FailingAdapterEvent(_Event):
        async def send(self, message: MessageChain) -> None:
            await super().send(message)
            raise RuntimeError("adapter")

    failing = _FailingAdapterEvent(
        event.message_str,
        event.message_obj,
        event.platform_meta,
        "failing-session",
    )
    with pytest.raises(RuntimeError, match="adapter"):
        await failing.send(MessageChain().message("payload"))


@pytest.mark.asyncio
async def test_delayed_background_callback_does_not_inherit_foreground_truth(
    event: _Event,
) -> None:
    _publish(event)
    release = asyncio.Event()

    async def delayed_callback() -> None:
        await release.wait()
        with event.agent_delivery_scope(
            DeliverySurface.BACKGROUND_NOTIFICATION,
            inherit_context=False,
        ):
            await event.send(MessageChain().message("job finished"))

    task = asyncio.create_task(delayed_callback())
    await asyncio.sleep(0)
    release.set()
    await task

    record = event.get_agent_delivery_observations()[-1]
    assert record.surface is DeliverySurface.BACKGROUND_NOTIFICATION
    assert record.completion_published is False
    assert record.completion_phase == "pre_completion"


@pytest.mark.asyncio
async def test_respond_stage_segmented_production_path_records_ordinals(
    event: _Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = RespondStage()
    stage.config = {}
    stage.platform_settings = {}
    stage.enable_seg = True
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    event.set_result(MessageEventResult(chain=[Plain("first"), Plain("second")]))

    async def no_hooks(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hooks)
    await stage.process(event)

    records = event.get_agent_delivery_observations()
    assert [record.segment_index for record in records] == [0, 1]
    assert [record.segment_count for record in records] == [2, 2]
    assert all(
        record.surface is DeliverySurface.TERMINAL_RESPONSE for record in records
    )


@pytest.mark.asyncio
async def test_respond_stage_live_tts_production_path_uses_live_surface(
    event: _Event,
) -> None:
    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}

    async def audio_stream():
        yield MessageChain(chain=[Plain("audio")], type="audio_chunk")

    stream = audio_stream()
    event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(stream)
    )

    with event.agent_live_tts_stream_scope(stream):
        await stage.process(event)

    records = event.get_agent_delivery_observations()
    assert len(records) == 1
    assert records[0].surface is DeliverySurface.LIVE_TTS_OUTPUT
    assert not event.consume_agent_live_tts_stream(stream)


def test_live_tts_binding_rejects_wrong_event_without_consuming_match(
    event: _Event,
) -> None:
    other = _Event(
        event.message_str,
        event.message_obj,
        event.platform_meta,
        "wrong-event",
    )
    stream = object()

    with event.agent_live_tts_stream_scope(stream):
        assert not other.consume_agent_live_tts_stream(stream)
        assert event.consume_agent_live_tts_stream(stream)
        assert not event.consume_agent_live_tts_stream(stream)


def test_observer_has_no_production_writer_api(event: _Event) -> None:
    forbidden = {
        "write_completion",
        "finish_run",
        "write_send",
        "write_evidence",
    }
    assert forbidden.isdisjoint(dir(event))
