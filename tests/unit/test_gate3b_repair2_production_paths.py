"""Production-entry coverage for Gate 3B-S0 Repair 2."""

import asyncio
from types import SimpleNamespace

import pytest

from astrbot.core.agent.claim_context import DeliverySurface
from astrbot.core.astr_main_agent import MainAgentBuildConfig
from astrbot.core.message.components import Plain, Record, Reply
from astrbot.core.message.message_event_result import (
    MessageChain,
    MessageEventResult,
    ResultContentType,
)
from astrbot.core.pipeline.process_stage.method.agent_sub_stages import (
    internal as internal_stage_module,
)
from astrbot.core.pipeline.process_stage.method.agent_sub_stages.internal import (
    InternalAgentSubStage,
)
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform_metadata import PlatformMetadata


class _TrackingEvent(AstrMessageEvent):
    def __init__(self, session_id: str = "session") -> None:
        message = AstrBotMessage()
        message.type = MessageType.FRIEND_MESSAGE
        message.self_id = "bot"
        message.session_id = session_id
        message.message_id = f"message-{session_id}"
        message.sender = MessageMember(user_id="user", nickname="User")
        message.message = [Plain("input")]
        message.message_str = "input"
        message.raw_message = None
        super().__init__(
            "input",
            message,
            PlatformMetadata(name="test", description="test", id="test"),
            session_id,
        )
        self.sent_chains: list[MessageChain] = []
        self.streaming_calls = 0
        self.streaming_chunks: list[MessageChain] = []

    async def send(self, message: MessageChain) -> None:
        await super().send(message)
        self.sent_chains.append(message)

    async def send_streaming(self, generator, use_fallback: bool = False) -> None:
        self.streaming_calls += 1
        await super().send_streaming(generator, use_fallback)
        async for chunk in generator:
            self.streaming_chunks.append(chunk)


def _respond_stage(*, segmented: bool) -> RespondStage:
    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = segmented
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    return stage


@pytest.mark.asyncio
async def test_segmented_send_metadata_tracks_actual_filtered_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _TrackingEvent()
    stage = _respond_stage(segmented=True)
    event.set_result(
        MessageEventResult(
            chain=[
                Reply(id="quoted", sender_id="user"),
                Plain("  "),
                Plain("first"),
                Plain("second"),
            ]
        )
    )

    async def no_hooks(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hooks)
    await stage.process(event)

    records = event.get_agent_delivery_observations()
    assert len(records) == len(event.sent_chains) == event._send_oper_count == 2
    assert [record.surface for record in records] == [
        DeliverySurface.TERMINAL_RESPONSE,
        DeliverySurface.TERMINAL_RESPONSE,
    ]
    assert [record.segment_index for record in records] == [0, 1]
    assert [record.segment_count for record in records] == [2, 2]
    assert [
        [type(component) for component in chain.chain]
        for chain in event.sent_chains
    ] == [[Reply, Plain], [Plain]]
    assert [
        chain.get_plain_text() for chain in event.sent_chains
    ] == ["first", "second"]


@pytest.mark.asyncio
async def test_terminal_single_send_has_no_segment_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _TrackingEvent()
    stage = _respond_stage(segmented=False)
    event.set_result(MessageEventResult(chain=[Plain("single")]))

    async def no_hooks(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hooks)
    await stage.process(event)

    records = event.get_agent_delivery_observations()
    assert len(records) == len(event.sent_chains) == event._send_oper_count == 1
    assert records[0].surface is DeliverySurface.TERMINAL_RESPONSE
    assert records[0].segment_index is None
    assert records[0].segment_count is None
    assert event.sent_chains[0].get_plain_text() == "single"


@pytest.mark.asyncio
async def test_record_split_uses_actual_send_count_without_content_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _TrackingEvent()
    stage = _respond_stage(segmented=False)
    event.set_result(
        MessageEventResult(chain=[Record(file="voice"), Plain("caption")])
    )

    async def no_hooks(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(respond_stage_module, "call_event_hook", no_hooks)
    await stage.process(event)

    records = event.get_agent_delivery_observations()
    assert len(records) == len(event.sent_chains) == event._send_oper_count == 2
    assert [record.segment_index for record in records] == [0, 1]
    assert [record.segment_count for record in records] == [2, 2]
    assert isinstance(event.sent_chains[0].chain[0], Record)
    assert event.sent_chains[0].chain[0].file == "voice"
    assert event.sent_chains[1].get_plain_text() == "caption"


@pytest.mark.asyncio
async def test_live_tts_internal_entry_reaches_respond_stage_and_is_one_shot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = _TrackingEvent()
    event.set_extra("action_type", "live")

    class _TTSProvider:
        def support_stream(self) -> bool:
            return True

        async def get_audio_stream(self, text_queue, audio_queue) -> None:
            await audio_queue.put(b"first-audio")
            await audio_queue.put(b"second-audio")
            await audio_queue.put(None)

    class _Runner:
        def __init__(self) -> None:
            self.run_context = SimpleNamespace(
                context=SimpleNamespace(event=event),
                messages=[],
            )
            self.req = None
            self.stats = SimpleNamespace(to_dict=lambda: {})
            self.provider = SimpleNamespace(get_model=lambda: "test")

        async def step(self):
            if False:
                yield None

        def done(self) -> bool:
            return True

        def was_aborted(self) -> bool:
            return False

        def get_final_llm_resp(self):
            return None

    runner = _Runner()
    provider = SimpleNamespace(
        provider_config={"api_base": ""},
        get_model=lambda: "test",
    )
    request = SimpleNamespace(system_prompt="", func_tool=None, conversation=None)

    async def build_agent(**kwargs):
        return SimpleNamespace(
            agent_runner=runner,
            provider_request=request,
            provider=provider,
            reset_coro=None,
        )

    async def no_hooks(*args, **kwargs) -> bool:
        return False

    monkeypatch.setattr(internal_stage_module, "build_main_agent", build_agent)
    monkeypatch.setattr(internal_stage_module, "call_event_hook", no_hooks)
    monkeypatch.setattr(
        internal_stage_module, "get_agent_execution_policy", lambda _: None
    )
    monkeypatch.setattr(internal_stage_module, "try_capture_follow_up", lambda _: None)
    monkeypatch.setattr(
        internal_stage_module, "register_active_runner", lambda *args: None
    )
    monkeypatch.setattr(
        internal_stage_module, "unregister_active_runner", lambda *args: None
    )

    internal_stage = InternalAgentSubStage()
    internal_stage.ctx = SimpleNamespace(
        plugin_manager=SimpleNamespace(
            context=SimpleNamespace(
                get_using_tts_provider=lambda _: _TTSProvider()
            )
        )
    )
    internal_stage.streaming_response = True
    internal_stage.unsupported_streaming_strategy = "realtime_segmenting"
    internal_stage.max_step = 1
    internal_stage.tool_call_timeout = 60
    internal_stage.main_agent_cfg = MainAgentBuildConfig(tool_call_timeout=60)
    internal_stage.agent_workflow_v2_enabled = False
    internal_stage.show_tool_use = False
    internal_stage.show_tool_call_result = False
    internal_stage.show_reasoning = False
    internal_stage.buffer_intermediate_messages = False

    production_entry = internal_stage.process(event, "")
    await anext(production_entry)
    await _respond_stage(segmented=False).process(event)
    await production_entry.aclose()

    records = event.get_agent_delivery_observations()
    assert event.streaming_calls == event._send_oper_count == 1
    assert len(records) == 1
    assert records[0].surface is DeliverySurface.LIVE_TTS_OUTPUT
    assert [chunk.type for chunk in event.streaming_chunks] == [
        "audio_chunk",
        "audio_chunk",
    ]
    assert len(event.streaming_chunks) == 2
    assert not event.consume_agent_live_tts_stream(event.get_result().async_stream)

    async def ordinary_stream():
        yield MessageChain().message("ordinary")

    event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(ordinary_stream())
    )
    await _respond_stage(segmented=False).process(event)

    assert event.streaming_calls == event._send_oper_count == 2
    assert [record.surface for record in event.get_agent_delivery_observations()] == [
        DeliverySurface.LIVE_TTS_OUTPUT,
        DeliverySurface.STREAMING_DELTA,
    ]
    assert event.streaming_chunks[-1].get_plain_text() == "ordinary"


@pytest.mark.asyncio
async def test_concurrent_live_tts_and_ordinary_streams_do_not_cross_surfaces() -> None:
    live_event = _TrackingEvent("live")
    ordinary_event = _TrackingEvent("ordinary")

    async def live_stream():
        await asyncio.sleep(0)
        yield MessageChain(chain=[Plain("audio")], type="audio_chunk")

    async def ordinary_stream():
        await asyncio.sleep(0)
        yield MessageChain().message("text")

    live_generator = live_stream()
    live_event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(live_generator)
    )
    ordinary_event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(ordinary_stream())
    )

    async def send_live() -> None:
        with live_event.agent_live_tts_stream_scope(live_generator):
            await _respond_stage(segmented=False).process(live_event)

    await asyncio.gather(
        send_live(), _respond_stage(segmented=False).process(ordinary_event)
    )

    assert [
        record.surface for record in live_event.get_agent_delivery_observations()
    ] == [DeliverySurface.LIVE_TTS_OUTPUT]
    assert [
        record.surface for record in ordinary_event.get_agent_delivery_observations()
    ] == [DeliverySurface.STREAMING_DELTA]
    assert live_event.streaming_calls == ordinary_event.streaming_calls == 1
    assert live_event.streaming_chunks[0].type == "audio_chunk"
    assert ordinary_event.streaming_chunks[0].get_plain_text() == "text"


@pytest.mark.asyncio
async def test_same_event_nested_live_tts_scopes_restore_outer_stream() -> None:
    event = _TrackingEvent("nested")

    async def stream(label: str):
        yield MessageChain(chain=[Plain(label)], type="audio_chunk")

    outer_stream = stream("outer")
    inner_stream = stream("inner")

    with event.agent_live_tts_stream_scope(outer_stream):
        with event.agent_live_tts_stream_scope(inner_stream):
            event.set_result(
                MessageEventResult()
                .set_result_content_type(ResultContentType.STREAMING_RESULT)
                .set_async_stream(inner_stream)
            )
            await _respond_stage(segmented=False).process(event)

        event.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(outer_stream)
        )
        await _respond_stage(segmented=False).process(event)

    assert [
        record.surface for record in event.get_agent_delivery_observations()
    ] == [DeliverySurface.LIVE_TTS_OUTPUT, DeliverySurface.LIVE_TTS_OUTPUT]
    assert [chunk.get_plain_text() for chunk in event.streaming_chunks] == [
        "inner",
        "outer",
    ]


@pytest.mark.asyncio
async def test_same_event_live_tts_bindings_are_task_local() -> None:
    event = _TrackingEvent("task-local")
    first_stream = object()
    second_stream = object()
    ready = asyncio.Event()
    entered = 0

    async def consume(stream: object) -> tuple[bool, bool]:
        nonlocal entered
        with event.agent_live_tts_stream_scope(stream):
            entered += 1
            if entered == 2:
                ready.set()
            await ready.wait()
            return (
                event.consume_agent_live_tts_stream(stream),
                event.consume_agent_live_tts_stream(stream),
            )

    assert await asyncio.gather(
        consume(first_stream), consume(second_stream)
    ) == [(True, False), (True, False)]


@pytest.mark.asyncio
async def test_same_event_concurrent_two_live_tts_streams_use_live_surface() -> None:
    event = _TrackingEvent("two-live-streams")
    ready = asyncio.Event()
    entered = 0

    async def send(label: str) -> None:
        nonlocal entered

        async def stream():
            await asyncio.sleep(0)
            yield MessageChain(chain=[Plain(label)], type="audio_chunk")

        live_stream = stream()
        with event.agent_live_tts_stream_scope(live_stream):
            entered += 1
            if entered == 2:
                ready.set()
            await ready.wait()
            event.set_result(
                MessageEventResult()
                .set_result_content_type(ResultContentType.STREAMING_RESULT)
                .set_async_stream(live_stream)
            )
            await _respond_stage(segmented=False).process(event)

    await asyncio.gather(send("first"), send("second"))

    assert [
        record.surface for record in event.get_agent_delivery_observations()
    ] == [DeliverySurface.LIVE_TTS_OUTPUT, DeliverySurface.LIVE_TTS_OUTPUT]
    assert event.streaming_calls == event._send_oper_count == 2
    assert sorted(
        chunk.get_plain_text() for chunk in event.streaming_chunks
    ) == ["first", "second"]


@pytest.mark.asyncio
async def test_exact_stream_mismatch_preserves_valid_live_tts_binding() -> None:
    event = _TrackingEvent("exact-stream")

    async def stream(label: str):
        yield MessageChain(chain=[Plain(label)], type="audio_chunk")

    valid_stream = stream("valid")
    wrong_stream = stream("wrong")
    with event.agent_live_tts_stream_scope(valid_stream):
        event.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(wrong_stream)
        )
        await _respond_stage(segmented=False).process(event)
        event.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(valid_stream)
        )
        await _respond_stage(segmented=False).process(event)

    assert [
        record.surface for record in event.get_agent_delivery_observations()
    ] == [DeliverySurface.STREAMING_DELTA, DeliverySurface.LIVE_TTS_OUTPUT]


@pytest.mark.asyncio
async def test_cross_event_live_tts_binding_is_rejected_at_respond_stage() -> None:
    owner = _TrackingEvent("binding-owner")
    other = _TrackingEvent("wrong-event")

    async def stream():
        yield MessageChain(chain=[Plain("audio")], type="audio_chunk")

    live_stream = stream()
    with owner.agent_live_tts_stream_scope(live_stream):
        other.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(live_stream)
        )
        await _respond_stage(segmented=False).process(other)
        owner.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(live_stream)
        )
        await _respond_stage(segmented=False).process(owner)

    assert [
        record.surface for record in other.get_agent_delivery_observations()
    ] == [DeliverySurface.STREAMING_DELTA]
    assert [
        record.surface for record in owner.get_agent_delivery_observations()
    ] == [DeliverySurface.LIVE_TTS_OUTPUT]


@pytest.mark.asyncio
async def test_live_tts_scope_exception_restores_outer_binding() -> None:
    event = _TrackingEvent("exception")

    async def stream(label: str):
        yield MessageChain(chain=[Plain(label)], type="audio_chunk")

    outer_stream = stream("outer")
    inner_stream = stream("inner")
    with event.agent_live_tts_stream_scope(outer_stream):
        with pytest.raises(RuntimeError, match="inner"):
            with event.agent_live_tts_stream_scope(inner_stream):
                raise RuntimeError("inner")
        event.set_result(
            MessageEventResult()
            .set_result_content_type(ResultContentType.STREAMING_RESULT)
            .set_async_stream(outer_stream)
        )
        await _respond_stage(segmented=False).process(event)

    assert [
        record.surface for record in event.get_agent_delivery_observations()
    ] == [DeliverySurface.LIVE_TTS_OUTPUT]
    assert event.streaming_chunks[0].get_plain_text() == "outer"


@pytest.mark.asyncio
async def test_cancelled_live_tts_scope_does_not_leak_to_next_stream() -> None:
    event = _TrackingEvent("cancelled")
    entered = asyncio.Event()

    async def cancelled_scope() -> None:
        with event.agent_live_tts_stream_scope(object()):
            entered.set()
            await asyncio.Future()

    task = asyncio.create_task(cancelled_scope())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async def ordinary_stream():
        yield MessageChain().message("ordinary")

    event.set_result(
        MessageEventResult()
        .set_result_content_type(ResultContentType.STREAMING_RESULT)
        .set_async_stream(ordinary_stream())
    )
    await _respond_stage(segmented=False).process(event)

    assert [
        record.surface for record in event.get_agent_delivery_observations()
    ] == [DeliverySurface.STREAMING_DELTA]
    assert event.streaming_chunks[0].get_plain_text() == "ordinary"
