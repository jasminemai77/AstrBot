"""Pipeline-owned reply dispatching services."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from enum import StrEnum

from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.astr_message_event import AstrMessageEvent


class PipelineReplySenderMode(StrEnum):
    """Explicit sender mode selected during Pipeline assembly."""

    INTERNAL = "internal"
    LEGACY_COMPATIBILITY = "legacy_compatibility"
    NO_REPLY = "no_reply"


class LegacyPipelineReplySender:
    """Temporary compatibility sender for adapters without internal transport."""

    mode = PipelineReplySenderMode.LEGACY_COMPATIBILITY

    async def send_pipeline_reply(self, event: AstrMessageEvent, chain: MessageChain) -> None:
        """Delegate to the adapter's existing public event send entrypoint."""
        await event.send(chain)

    async def send_pipeline_streaming(
        self, event: AstrMessageEvent, generator: AsyncGenerator, use_fallback: bool = False
    ) -> None:
        """Preserve the adapter's existing public streaming behavior."""
        await event.send_streaming(generator, use_fallback=use_fallback)


class NoReplyPipelineSender:
    """Explicit no-reply mode that rejects accidental ordinary replies."""

    mode = PipelineReplySenderMode.NO_REPLY

    async def send_pipeline_reply(self, event: AstrMessageEvent, chain: MessageChain) -> None:
        """Reject a reply routed to a no-reply adapter before transport."""
        raise RuntimeError("Pipeline reply is unsupported for this adapter")

    async def send_pipeline_streaming(
        self, event: AstrMessageEvent, generator: AsyncGenerator, use_fallback: bool = False
    ) -> None:
        """Reject streaming routed to a no-reply adapter before transport."""
        raise RuntimeError("Pipeline streaming is unsupported for this adapter")


class PipelineReplyDispatcher:
    """Dispatch ordinary replies through an explicit Pipeline-owned service."""

    def __init__(self, sender_resolver: Callable[[AstrMessageEvent], object | None]):
        self._sender_resolver = sender_resolver

    def _sender(self, event: AstrMessageEvent):
        sender = self._sender_resolver(event)
        if sender is None:
            raise RuntimeError("Pipeline reply sender is unavailable")
        return sender

    async def send(self, event: AstrMessageEvent, chain: MessageChain) -> None:
        """Send one ordinary Pipeline reply through the resolved adapter sender."""
        sender = self._sender(event)
        await sender.send_pipeline_reply(event, chain)

    async def send_streaming(
        self,
        event: AstrMessageEvent,
        generator: AsyncGenerator,
        use_fallback: bool = False,
    ) -> None:
        """Send a Pipeline stream without entering public Event APIs."""
        sender = self._sender(event)
        await sender.send_pipeline_streaming(event, generator, use_fallback)
