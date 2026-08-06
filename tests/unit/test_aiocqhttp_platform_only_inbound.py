"""Tests for Platform-only OneBot inbound transport observation."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
    AiocqhttpAdapter,
)


def _adapter() -> AiocqhttpAdapter:
    """Create a minimal adapter without starting a OneBot transport."""
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.platform_only_inbound_transport_event_count = 0
    adapter.platform_only_inbound_event_type_observed = False
    adapter.platform_only_inbound_received_by_current_run = False
    adapter.platform_only_inbound_timestamp_present = False
    adapter.convert_message = AsyncMock()
    adapter.handle_msg = AsyncMock()
    return adapter


@pytest.mark.asyncio
async def test_platform_only_observes_one_inbound_without_dispatch(monkeypatch) -> None:
    """Test that Platform-only mode records an inbound event before conversion."""
    monkeypatch.setenv("ASTRBOT_BASE_RUNTIME_PLATFORM_ONLY", "1")
    adapter = _adapter()
    secret = "inbound-message-must-not-be-logged"

    with patch(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter.logger"
    ) as logger:
        await adapter._handle_transport_event(
            {"message": secret}, record_inbound=True, failure_label="group"
        )

    assert adapter.platform_only_inbound_transport_event_count == 1
    assert adapter.platform_only_inbound_event_type_observed is True
    assert adapter.platform_only_inbound_received_by_current_run is True
    assert adapter.platform_only_inbound_timestamp_present is True
    adapter.convert_message.assert_not_awaited()
    adapter.handle_msg.assert_not_awaited()
    assert secret not in str(logger.info.call_args)


@pytest.mark.asyncio
async def test_platform_only_ignores_non_message_transport_events(monkeypatch) -> None:
    """Test that control events do not count as the authorized inbound message."""
    monkeypatch.setenv("ASTRBOT_BASE_RUNTIME_PLATFORM_ONLY", "1")
    adapter = _adapter()

    await adapter._handle_transport_event(
        {"notice": "control"}, record_inbound=False, failure_label="notice"
    )

    assert adapter.platform_only_inbound_transport_event_count == 0
    adapter.convert_message.assert_not_awaited()
    adapter.handle_msg.assert_not_awaited()


@pytest.mark.asyncio
async def test_normal_mode_keeps_existing_conversion_and_dispatch(monkeypatch) -> None:
    """Test that the regular adapter path still converts and dispatches events."""
    monkeypatch.setenv("ASTRBOT_BASE_RUNTIME_PLATFORM_ONLY", "0")
    adapter = _adapter()
    message = MagicMock()
    adapter.convert_message.return_value = message

    await adapter._handle_transport_event(
        {"message": "ordinary"}, record_inbound=True, failure_label="group"
    )

    adapter.convert_message.assert_awaited_once()
    adapter.handle_msg.assert_awaited_once_with(message)
    assert adapter.platform_only_inbound_transport_event_count == 0
