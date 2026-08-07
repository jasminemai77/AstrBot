"""B2.4s real production ingress contract.

The test uses the production EventBus, PipelineScheduler, registered stages,
semantic-router Star handler, InternalAgentSubStage, and AgentRunner. Only the
provider network boundary is deterministic.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import astrbot.core.provider.sources.openai_source  # noqa: F401
from astrbot.core.agent.tool import ToolSet
from astrbot.core.event_bus import EventBus
from astrbot.core.pipeline.context import PipelineContext
from astrbot.core.pipeline.process_stage.method.agent_sub_stages import (
    internal as internal_module,
)
from astrbot.core.pipeline.respond import stage as respond_stage_module
from astrbot.core.pipeline.scheduler import PipelineScheduler
from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.platform.astrbot_message import AstrBotMessage, MessageMember
from astrbot.core.platform.message_type import MessageType
from astrbot.core.platform.platform import Platform
from astrbot.core.platform.platform_metadata import PlatformMetadata
from astrbot.core.provider.entities import LLMResponse
from astrbot.core.provider.provider import Provider
from astrbot.core.star.star import star_map
from astrbot.core.star.star_handler import star_handlers_registry
from data.plugins.astrbot_plugin_semantic_router.main import SemanticRouterPlugin


class _DeterministicProvider(Provider):
    """Provider fake replacing only the external model network boundary."""

    def __init__(self) -> None:
        super().__init__({"id": "b24s-provider", "type": "openai_chat_completion"}, {})
        self.calls = 0

    async def get_models(self) -> list[str]:
        return ["deterministic"]

    def get_current_key(self) -> str:
        return "deterministic"

    def set_key(self, key: str) -> None:
        del key

    async def text_chat(self, **kwargs) -> LLMResponse:
        del kwargs
        self.calls += 1
        return LLMResponse(role="assistant", completion_text="deterministic reply")

    async def text_chat_stream(self, **kwargs):
        yield await self.text_chat(**kwargs)


class _Event(AstrMessageEvent):
    def __init__(self) -> None:
        message = AstrBotMessage()
        message.type = MessageType.FRIEND_MESSAGE
        message.self_id = "bot"
        message.session_id = "session"
        message.message_id = "input"
        message.sender = MessageMember(user_id="user", nickname="User")
        message.message = []
        message.message_str = "hello"
        message.raw_message = None
        super().__init__(
            "input",
            message,
            PlatformMetadata(name="aiocqhttp", description="test", id="b24s"),
            "session",
        )
        self.platform_meta.support_proactive_message = False
        self.sent = []

    async def send(self, message) -> None:
        self.sent.append(message)


class _Platform(Platform):
    def __init__(self, sender, event_queue) -> None:
        super().__init__({"id": "b24s"}, event_queue)
        self._pipeline_reply_sender = sender

    def meta(self):
        return PlatformMetadata(name="aiocqhttp", description="B2.4s", id="b24s")

    async def run(self):
        return None


class _PlatformManager:
    def __init__(self, platform) -> None:
        self.platform = platform

    def get_insts(self):
        return [self.platform]


class _ConfigManager:
    def get_conf_info(self, _origin: str) -> dict[str, str]:
        return {"id": "b24s", "name": "B2.4s"}


async def _async_none(*_args, **_kwargs):
    return None


async def _async_conversation(*_args, **_kwargs):
    return "conversation"


async def _async_conversation_object(*_args, **_kwargs):
    return SimpleNamespace(history="[]", cid="b24s-conversation", token_usage=0)


@pytest.mark.asyncio
async def test_real_eventbus_pipeline_ingress_trace(
    monkeypatch: pytest.MonkeyPatch,
    astrbot_config,
    mock_context,
) -> None:
    """A production event reaches one real AgentRunner result and one send."""

    config = astrbot_config
    config["provider_settings"].update(
        {
            "enable": True,
            "agent_runner_type": "local",
            "streaming_response": False,
            "semantic_planner_enabled": False,
            "computer_use_runtime": "none",
            "add_cron_tools": False,
            "proactive_capability": {"add_cron_tools": False},
        }
    )
    config["computer_use_runtime"] = "none"
    config["provider_settings"]["computer_use_runtime"] = "none"
    config["provider_settings"]["add_cron_tools"] = False
    config["provider_settings"]["proactive_capability"] = {"add_cron_tools": False}
    provider = _DeterministicProvider()
    event_queue: asyncio.Queue[_Event] = asyncio.Queue()
    event = _Event()
    trace: list[str] = ["event_created"]
    assert event.get_result() is None

    async def send_pipeline_reply(current_event, chain):
        trace.append("dispatcher_enter")
        await current_event.send(chain)

    class _Sender:
        mode = SimpleNamespace(value="INTERNAL")

        async def send_pipeline_reply(self, current_event, chain):
            await send_pipeline_reply(current_event, chain)

        async def send_pipeline_streaming(
            self, current_event, generator, use_fallback=False
        ):
            del use_fallback
            async for _ in generator:
                pass
            await current_event.send(None)

    platform = _Platform(_Sender(), event_queue)

    class _ProviderManager:
        def __init__(self) -> None:
            self.provider_insts = [provider]
            self.inst_map = {"b24s-provider": provider}
            self.llm_tools = SimpleNamespace(
                func_list=[],
                get_full_tool_set=lambda: ToolSet(),
                get_builtin_tool=lambda tool_cls: SimpleNamespace(
                    name=getattr(tool_cls, "__name__", str(tool_cls)),
                    active=True,
                ),
            )

        def get_using_provider(self, **_kwargs):
            return provider

        def get_provider_by_id(self, _provider_id):
            return provider

    provider_manager = _ProviderManager()
    context = mock_context
    context._config = config
    context.provider_manager = provider_manager
    context.conversation_manager.get_curr_conversation_id = _async_none
    context.conversation_manager.new_conversation = _async_conversation
    context.conversation_manager.get_conversation = _async_conversation_object
    context.conversation_manager.update_conversation = _async_none
    context.kb_manager = SimpleNamespace(
        get_knowledge_base=lambda *_args, **_kwargs: None,
        search=lambda *_args, **_kwargs: [],
    )
    context.get_using_tts_provider = lambda *_args, **_kwargs: None

    async def resolve_persona(**_kwargs):
        return (None, None, None, False)

    context.persona_manager.resolve_selected_persona = resolve_persona
    context.persona_manager.get_persona_v3_by_id = lambda *_args, **_kwargs: None
    plugin_manager = SimpleNamespace(context=context)
    pipeline_context = PipelineContext(config, plugin_manager, "b24s")
    scheduler = PipelineScheduler(pipeline_context, _PlatformManager(platform))
    await scheduler.initialize()

    route_plugin = SemanticRouterPlugin(
        context,
        {
            "semantic_planner_enabled": False,
            "capability_routing_enabled": False,
            "direct_search_enabled": False,
            "context_enabled": False,
        },
    )
    for md in star_handlers_registry:
        if md.handler_module_path == SemanticRouterPlugin.__module__:
            md.handler = getattr(route_plugin, md.handler_name)
    star_map[SemanticRouterPlugin.__module__].activated = True

    original_internal = internal_module.InternalAgentSubStage.process
    original_run_agent = internal_module.run_agent
    original_respond = respond_stage_module.RespondStage.process
    original_set_result = event.set_result
    original_send = event.send

    async def traced_internal(self, current_event, *args, **kwargs):
        trace.append("internal_agent_substage_enter")
        async for item in original_internal(self, current_event, *args, **kwargs):
            yield item

    async def traced_run_agent(*args, **kwargs):
        trace.append("agent_runner_enter")
        async for item in original_run_agent(*args, **kwargs):
            yield item

    async def traced_respond(self, current_event, *args, **kwargs):
        trace.append("respond_stage_enter")
        result = original_respond(self, current_event, *args, **kwargs)
        if hasattr(result, "__aiter__"):
            async for item in result:
                yield item
        else:
            await result

    def traced_set_result(result):
        trace.append("event_result_written")
        original_set_result(result)

    async def traced_send(message):
        trace.append("send_enter")
        await original_send(message)

    monkeypatch.setattr(
        internal_module.InternalAgentSubStage, "process", traced_internal
    )
    monkeypatch.setattr(internal_module, "run_agent", traced_run_agent)
    monkeypatch.setattr(respond_stage_module.RespondStage, "process", traced_respond)
    event.set_result = traced_set_result  # type: ignore[method-assign]
    event.send = traced_send  # type: ignore[method-assign]

    bus = EventBus(event_queue, {"b24s": scheduler}, _ConfigManager())
    original_dispatch = bus.dispatch

    async def traced_dispatch():
        trace.append("event_bus_dispatch")
        await original_dispatch()

    original_execute = scheduler.execute

    async def traced_execute(current_event):
        trace.append("pipeline_scheduler_enter")
        await original_execute(current_event)

    original_route = route_plugin.route_message

    async def traced_route(current_event):
        trace.append("semantic_router_enter")
        async for item in original_route(current_event):
            yield item

    route_plugin.route_message = traced_route  # type: ignore[method-assign]
    for md in star_handlers_registry:
        if (
            md.handler_module_path == SemanticRouterPlugin.__module__
            and md.handler_name == "route_message"
        ):
            md.handler = traced_route
    original_commit_event = platform.commit_event

    def traced_commit_event(current_event):
        trace.append("platform_commit_event")
        original_commit_event(current_event)

    platform.commit_event = traced_commit_event  # type: ignore[method-assign]
    platform.commit_event(event)
    scheduler.execute = traced_execute  # type: ignore[method-assign]
    dispatch_task = asyncio.create_task(traced_dispatch())
    try:
        for _ in range(500):
            if event.sent:
                break
            await asyncio.sleep(0.01)
    finally:
        dispatch_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await dispatch_task

    assert provider.calls == 1
    assert len(event.sent) == 1
    assert trace.index("platform_commit_event") < trace.index("event_bus_dispatch")
    assert trace.index("event_bus_dispatch") < trace.index("pipeline_scheduler_enter")
    assert trace.index("pipeline_scheduler_enter") < trace.index(
        "semantic_router_enter"
    )
    assert trace.index("semantic_router_enter") < trace.index(
        "internal_agent_substage_enter"
    )
    assert trace.index("internal_agent_substage_enter") < trace.index(
        "agent_runner_enter"
    )
    assert trace.index("agent_runner_enter") < trace.index("event_result_written")
    assert trace.index("event_result_written") < trace.index("dispatcher_enter")
    assert "respond_stage_enter" in trace
    assert trace.index("event_result_written") < trace.index("send_enter")
    assert trace.index("dispatcher_enter") < trace.index("send_enter")
    assert "event_result_written" in trace
