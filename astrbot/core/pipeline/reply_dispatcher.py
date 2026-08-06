"""Pipeline-owned reply dispatching services."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable

from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.astr_message_event import AstrMessageEvent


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
