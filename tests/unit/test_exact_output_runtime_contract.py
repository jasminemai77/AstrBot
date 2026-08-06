"""Focused exact-output contract propagation tests."""

from __future__ import annotations

from contextlib import nullcontext
from unittest.mock import AsyncMock

import pytest

from astrbot.core.message.message_event_result import MessageChain, MessageEventResult
from astrbot.core.pipeline.respond.stage import RespondStage
from astrbot.core.pipeline.result_decorate.stage import ResultDecorateStage


class _ExactOutputDecorateEvent:
    """Minimal event used to verify the decorator boundary."""

    def __init__(self) -> None:
        self.extras = {
            "response_contract": {"type": "EXACT_OUTPUT", "text": "first\nsecond"}
        }
        self.result = MessageEventResult().message("first\nsecond")

    def get_result(self):
        """Return the prebuilt response result.

        Returns:
            The current event result.
        """
        return self.result

    def get_extra(self, key: str, default=None):
        """Return one event-local extra value.

        Args:
            key: Extra key to look up.
            default: Value returned for an absent key.

        Returns:
            The stored or default value.
        """
        return self.extras.get(key, default)

    def set_extra(self, key: str, value) -> None:
        """Store an event-local extra value.

        Args:
            key: Extra key to store.
            value: Value to save.
        """
        self.extras[key] = value


@pytest.mark.asyncio
async def test_exact_output_skips_result_decorators_and_meme_hooks() -> None:
    """EXACT_OUTPUT bypasses all decorator work without replacing the result."""
    event = _ExactOutputDecorateEvent()
    stage = ResultDecorateStage.__new__(ResultDecorateStage)

    process = stage.process(event)
    if process is not None:
        async for _ in process:
            pass

    assert event.get_extra("response_diversity_skipped") is True
    assert event.get_extra("meme_manager_skipped") is True
    assert event.result.chain[0].text == "first\nsecond"


@pytest.mark.asyncio
async def test_canary_exact_reply_replaces_terminal_chain_with_one_plain_segment() -> (
    None
):
    """The Canary terminal boundary emits one literal text segment only."""
    extras = {"exact_reply_contract": {"expected_text": "APINEBULA_QQ_TEXT_OK"}}
    sent = AsyncMock()
    event = type(
        "ExactReplyEvent",
        (),
        {
            "get_extra": lambda _self, key, default=None: extras.get(key, default),
            "set_extra": lambda _self, key, value: extras.__setitem__(key, value),
            "claim_visible_response_bundle": lambda _self: True,
            "build_terminal_delivery_request": lambda _self, _chain: None,
            "agent_delivery_scope": lambda _self, *_args, **_kwargs: nullcontext(),
            "send": sent,
        },
    )()
    stage = RespondStage.__new__(RespondStage)

    await stage._send_terminal_chain(
        event,
        MessageChain().message("decorated or non-literal output"),
        segment_index=None,
        segment_count=None,
    )

    sent.assert_awaited_once()
    terminal_chain = sent.await_args.args[0]
    assert len(terminal_chain.chain) == 1
    assert terminal_chain.chain[0].text == "APINEBULA_QQ_TEXT_OK"
    assert extras["exact_reply_terminal_transform"] == "SINGLE_PLAIN"
