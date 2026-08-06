"""Tests for exact-output auxiliary send protection at the OneBot boundary."""

from __future__ import annotations

import pytest

from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
    AiocqhttpMessageEvent,
)


class _ExactOutputEvent:
    """Minimal event shape needed before the aiocqhttp network call."""

    event_correlation_id = "event-correlation"

    def __init__(self) -> None:
        self.extras = {"response_contract": {"type": "EXACT_OUTPUT", "text": "x"}}

    def get_extra(self, key: str, default=None):
        """Return an event-local value.

        Args:
            key: Requested extra key.
            default: Value returned when the key is absent.

        Returns:
            The stored or default value.
        """
        return self.extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        """Store an event-local value.

        Args:
            key: Extra key to set.
            value: Value to keep for the event.
        """
        self.extras[key] = value


@pytest.mark.asyncio
async def test_exact_output_blocks_unbound_auxiliary_send_before_network() -> None:
    """An exact-output send needs both the current event and response bundle."""
    event = _ExactOutputEvent()

    await AiocqhttpMessageEvent.send(event, MessageChain())

    assert event.get_extra("exact_output_auxiliary_send_blocked") is True
