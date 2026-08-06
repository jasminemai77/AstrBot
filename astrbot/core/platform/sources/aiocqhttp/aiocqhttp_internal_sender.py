"""Internal aiocqhttp sender used exclusively by the Pipeline dispatcher."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable

from aiocqhttp import Event

from astrbot.core.message.components import File, Node, Nodes, Plain
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.astr_message_event import AstrMessageEvent

from .aiocqhttp_message_event import AiocqhttpMessageEvent


class AiocqhttpInternalReplySender:
    """Expand Pipeline chains through an adapter-bound callable."""

    def __init__(self, bot, call_action: Callable[..., Awaitable] | None = None):
        self._bot = bot
        if call_action is None:
            raise ValueError("Pipeline raw transport is required")
        self._call_action = call_action

    async def _dispatch_send(self, event, is_group, session_id, messages) -> None:
        session_id_int = (
            int(session_id) if session_id and str(session_id).isdigit() else None
        )
        routing = (
            {"self_id": event["self_id"]}
            if isinstance(event, Event) and event.get("self_id")
            else {}
        )
        if is_group and session_id_int is not None:
            await self._call_action(
                "send_group_msg",
                group_id=session_id_int,
                message=messages,
                **routing,
            )
        elif not is_group and session_id_int is not None:
            await self._call_action(
                "send_private_msg",
                user_id=session_id_int,
                message=messages,
                **routing,
            )
        else:
            raise ValueError("Pipeline reply target is unavailable")

    async def _dispatch(self, event: AstrMessageEvent, chain: MessageChain) -> None:
        is_group = bool(event.get_group_id())
        session_id = event.get_group_id() if is_group else event.get_sender_id()
        raw_event = getattr(event.message_obj, "raw_message", None)
        mixed = any(isinstance(segment, Node | Nodes | File) for segment in chain.chain)
        if not mixed:
            messages = await AiocqhttpMessageEvent._parse_onebot_json(chain)
            if messages:
                await self._dispatch_send(raw_event, is_group, session_id, messages)
            return
        for segment in chain.chain:
            if isinstance(segment, Node | Nodes):
                nodes = Nodes([segment]) if isinstance(segment, Node) else segment
                payload = await nodes.to_dict()
                payload["group_id" if is_group else "user_id"] = session_id
                if isinstance(raw_event, Event) and raw_event.get("self_id"):
                    payload["self_id"] = raw_event["self_id"]
                await self._call_action(
                    "send_group_forward_msg"
                    if is_group
                    else "send_private_forward_msg",
                    **payload,
                )
            else:
                messages = await AiocqhttpMessageEvent._parse_onebot_json(
                    MessageChain([segment])
                )
                if messages:
                    await self._dispatch_send(
                        raw_event, is_group, session_id, messages
                    )
                    if isinstance(segment, File):
                        await asyncio.sleep(0.5)

    async def send_pipeline_reply(
        self, event: AstrMessageEvent, chain: MessageChain
    ) -> None:
        """Send one complete Pipeline message chain."""
        await self._dispatch(event, chain)

    async def send_pipeline_streaming(
        self, event: AstrMessageEvent, generator, use_fallback: bool = False
    ) -> None:
        """Send streaming chunks without public Event APIs."""
        if not use_fallback:
            buffer = None
            async for chain in generator:
                if buffer is None:
                    buffer = chain
                else:
                    buffer.chain.extend(chain.chain)
            if buffer:
                buffer.squash_plain()
                await self._dispatch(event, buffer)
            return

        text_buffer = ""
        pattern = re.compile(r"[^。！？!?…]+[。！？!?…]+")
        async for chain in generator:
            for component in chain.chain:
                if isinstance(component, Plain):
                    text_buffer += component.text
                    match = pattern.search(text_buffer)
                    if match:
                        await self._dispatch(
                            event, MessageChain([Plain(match.group())])
                        )
                        text_buffer = text_buffer[match.end() :]
                else:
                    if text_buffer.strip():
                        await self._dispatch(
                            event, MessageChain([Plain(text_buffer)])
                        )
                        text_buffer = ""
                    await self._dispatch(event, MessageChain([component]))
        if text_buffer.strip():
            await self._dispatch(event, MessageChain([Plain(text_buffer)]))
