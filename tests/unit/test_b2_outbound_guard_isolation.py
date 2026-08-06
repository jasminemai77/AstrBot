"""B2.3 contracts for ordinary replies at the real OneBot send boundary."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from astrbot.core.message.components import Plain
from astrbot.core.message.message_event_result import MessageEventResult
from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDenyPolicy,
    UnboundUserVisibleOutboundError,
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


class _AdapterBackedOneBot:
    """Minimal SDK-facing bot that crosses the real adapter guard boundary."""

    def __init__(self, adapter: AiocqhttpAdapter) -> None:
        self._adapter = adapter

    async def send_private_msg(self, **params) -> object:
        """Delegate the SDK action to the adapter's production guard."""

        return await self._adapter._guarded_onebot_api_call_action(
            "send_private_msg", **params
        )


def _adapter_with_raw_sdk_call(
    monkeypatch: pytest.MonkeyPatch,
    *,
    deny_enabled: bool = False,
) -> AiocqhttpAdapter:
    """Build the production guard with only its final SDK call replaced.

    Args:
        monkeypatch: Pytest environment control for normal outbound mode.

    Returns:
        Adapter carrying a real policy and a recording external SDK boundary.
    """

    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1" if deny_enabled else "0")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock(
        return_value={"status": "ok", "data": {"message_id": "onebot-1"}}
    )
    return adapter


def _ordinary_event(adapter: AiocqhttpAdapter, event_id: str) -> AiocqhttpMessageEvent:
    """Create a real current-request event with a normal result target.

    Args:
        adapter: Adapter whose actual final guard receives the SDK action.
        event_id: Unique inbound message id to keep evidence-store state isolated.

    Returns:
        An aiocqhttp event representing an inbound private user request.
    """

    message = AstrBotMessage()
    message.type = MessageType.FRIEND_MESSAGE
    message.self_id = "bot-1"
    message.session_id = "10001"
    message.message_id = event_id
    message.sender = MessageMember(user_id="10001", nickname="ordinary-user")
    message.message = [Plain("question")]
    message.message_str = "question"
    message.raw_message = None
    return AiocqhttpMessageEvent(
        message_str="question",
        message_obj=message,
        platform_meta=PlatformMetadata(
            name="aiocqhttp",
            description="B2.3 test adapter",
            id="b23-test",
        ),
        session_id="10001",
        bot=_AdapterBackedOneBot(adapter),  # type: ignore[arg-type]
    )


def _stage() -> RespondStage:
    """Build a RespondStage using the one-chain ordinary response path."""

    stage = RespondStage()
    stage.config = {"provider_settings": {}}
    stage.platform_settings = {}
    stage.enable_seg = False
    stage.only_llm_result = False
    stage.interval_method = "random"
    stage.interval = [0, 0]
    stage.reply_dispatcher = PipelineReplyDispatcher(
        lambda event: AiocqhttpInternalReplySender(
            event.bot, event.bot._adapter._raw_onebot_api_call_action
        )
    )
    return stage


async def _no_hook(*_args, **_kwargs) -> bool:
    """Exclude plugin hook dispatch from this transport-boundary contract."""

    return False


@pytest.mark.asyncio
async def test_ordinary_result_reaches_adapter_without_bundle_claim_or_permit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A current-request result reaches OneBot once without controlled authority."""

    adapter = _adapter_with_raw_sdk_call(monkeypatch)
    event = _ordinary_event(adapter, f"ordinary-unclaimed-{uuid.uuid4().hex}")
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    adapter._raw_onebot_api_call_action.assert_awaited_once()
    action = adapter._raw_onebot_api_call_action.await_args.args[0]
    params = adapter._raw_onebot_api_call_action.await_args.kwargs
    assert action == "send_private_msg"
    assert params["user_id"] == 10001
    assert event._send_oper_count == 0
    assert event.get_extra("agent_response_bundle_claimed") is not True
    assert event.get_extra("agent_response_bundle_id") is None
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_unbound_direct_adapter_send_remains_denied_before_sdk_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An arbitrary plugin-style direct send remains blocked without event scope."""

    adapter = _adapter_with_raw_sdk_call(monkeypatch)

    with pytest.raises(UnboundUserVisibleOutboundError) as error:
        await adapter._guarded_onebot_api_call_action(
            "send_private_msg", user_id=10001, message=[]
        )

    assert error.value.status == "DENIED_UNBOUND_USER_VISIBLE_OUTBOUND"
    adapter._raw_onebot_api_call_action.assert_not_awaited()
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_ordinary_current_event_isolated_from_global_deny_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ordinary current-event path must not disable the global safety boundary.

    The expected B2.3 behavior is a narrowly scoped exception for this real
    RespondStage-owned event only; arbitrary direct sends remain denied above.
    """

    adapter = _adapter_with_raw_sdk_call(monkeypatch, deny_enabled=True)
    event = _ordinary_event(adapter, f"ordinary-global-deny-{uuid.uuid4().hex}")
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    adapter._raw_onebot_api_call_action.assert_awaited_once()
    assert adapter.global_outbound_deny_policy.snapshot().outbound_denied_count == 0


@pytest.mark.asyncio
async def test_adapter_failure_is_not_recorded_as_a_successful_event_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real final-boundary failure cannot be turned into a successful send."""

    adapter = _adapter_with_raw_sdk_call(monkeypatch)
    adapter._raw_onebot_api_call_action.side_effect = RuntimeError("sdk unavailable")
    event = _ordinary_event(adapter, f"ordinary-sdk-failure-{uuid.uuid4().hex}")
    event.set_result(MessageEventResult(chain=[Plain("answer")]))
    monkeypatch.setattr(respond_stage_module, "call_event_hook", _no_hook)

    await _stage().process(event)

    adapter._raw_onebot_api_call_action.assert_awaited_once()
    assert event._send_oper_count == 0
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0
