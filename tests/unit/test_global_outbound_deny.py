"""Tests for the final OneBot global outbound-deny boundary."""

import asyncio
import logging
from unittest.mock import AsyncMock

import pytest
from aiocqhttp.api_impl import HttpApi, WebSocketReverseApi

from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDeniedError,
    GlobalOutboundDenyPolicy,
    OneBotActionCategory,
    UnboundUserVisibleOutboundError,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
    AiocqhttpAdapter,
)


@pytest.mark.parametrize(
    "action",
    [
        "send_msg",
        "send_private_msg",
        "send_group_msg",
        "send_group_forward_msg",
        "send_private_forward_msg",
        "upload_group_file",
        "set_group_ban",
        "delete_msg",
        "send_like",
    ],
)
def test_global_deny_rejects_known_user_visible_actions(monkeypatch, action) -> None:
    """Test that known visible and administrative actions fail before I/O."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    policy = GlobalOutboundDenyPolicy()

    with pytest.raises(GlobalOutboundDeniedError) as error:
        policy.authorize(action)

    assert error.value.status == "DENIED_BY_GLOBAL_OUTBOUND_POLICY"
    counters = policy.snapshot()
    assert counters.outbound_attempt_count == 1
    assert counters.outbound_denied_count == 1
    assert counters.network_send_call_count == 0


def test_global_deny_rejects_unknown_actions_fail_closed(monkeypatch) -> None:
    """Test that unclassified OneBot actions cannot become a bypass."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    policy = GlobalOutboundDenyPolicy()

    with pytest.raises(GlobalOutboundDeniedError):
        policy.authorize("unclassified_side_effect")

    counters = policy.snapshot()
    assert counters.unknown_action_denied_count == 1
    assert counters.network_send_call_count == 0


def test_global_deny_allows_only_explicit_read_only_actions(monkeypatch) -> None:
    """Test that an explicitly audited status query remains available."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    policy = GlobalOutboundDenyPolicy()

    assert policy.authorize("get_status") is OneBotActionCategory.READ_ONLY
    counters = policy.snapshot()
    assert counters.read_only_action_allowed_count == 1
    assert counters.outbound_denied_count == 0


@pytest.mark.parametrize("value", [None, "0"])
def test_global_deny_default_and_zero_preserve_normal_behavior(
    monkeypatch, value
) -> None:
    """Test that the control does not change normal production behavior by default."""
    if value is None:
        monkeypatch.delenv(GLOBAL_OUTBOUND_DENY_ENV, raising=False)
    else:
        monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, value)
    policy = GlobalOutboundDenyPolicy()

    assert policy.authorize("send_msg") is OneBotActionCategory.USER_VISIBLE
    policy.record_network_send_call(OneBotActionCategory.USER_VISIBLE)
    assert policy.snapshot().network_send_call_count == 1


def test_global_deny_invalid_value_fails_closed(monkeypatch) -> None:
    """Test that malformed controls enable the denial boundary."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "invalid")
    policy = GlobalOutboundDenyPolicy()

    with pytest.raises(GlobalOutboundDeniedError):
        policy.authorize("send_msg")


@pytest.mark.asyncio
async def test_adapter_boundary_denies_before_raw_onebot_call(monkeypatch) -> None:
    """Test that the adapter never invokes the raw client after a denial."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock()

    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._guarded_onebot_api_call_action("send_group_msg")

    adapter._raw_onebot_api_call_action.assert_not_awaited()
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_adapter_blocks_unbound_visible_action_before_network(
    monkeypatch,
) -> None:
    """A direct user-visible action cannot bypass response-bundle correlation."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "0")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock()
    monkeypatch.setattr(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter.get_agent_outbound_audit_hashes",
        lambda: ("", ""),
    )

    with pytest.raises(UnboundUserVisibleOutboundError):
        await adapter._guarded_onebot_api_call_action("send_msg")

    adapter._raw_onebot_api_call_action.assert_not_awaited()
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_adapter_allows_a_response_bundle_fragment(monkeypatch) -> None:
    """A bound fragment remains eligible for the normal final action boundary."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "0")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock(
        return_value={"status": "ok", "retcode": 0}
    )
    monkeypatch.setattr(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter.get_agent_outbound_audit_hashes",
        lambda: ("event-hash", "bundle-hash"),
    )

    await adapter._guarded_onebot_api_call_action("send_msg")

    adapter._raw_onebot_api_call_action.assert_awaited_once()


@pytest.mark.asyncio
async def test_adapter_boundary_passes_explicit_read_only_action(monkeypatch) -> None:
    """Test that the single boundary preserves audited read-only action access."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock(
        return_value={"status": "ok", "retcode": 0}
    )

    result = await adapter._guarded_onebot_api_call_action("get_status")

    assert result == {"status": "ok", "retcode": 0}
    adapter._raw_onebot_api_call_action.assert_awaited_once_with("get_status")


@pytest.mark.asyncio
async def test_platform_send_receipt_is_sanitized(monkeypatch, caplog) -> None:
    """Test that the shared action boundary records hashes instead of raw IDs."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "0")
    adapter = AiocqhttpAdapter.__new__(AiocqhttpAdapter)
    adapter.global_outbound_deny_policy = GlobalOutboundDenyPolicy()
    adapter._raw_onebot_api_call_action = AsyncMock(
        return_value={
            "status": "ok", "retcode": 0, "data": {"message_id": "secret-id"}
        }
    )
    monkeypatch.setattr(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter.get_agent_outbound_audit_hashes",
        lambda: ("event-hash", "bundle-hash"),
    )

    with caplog.at_level(logging.INFO):
        await adapter._guarded_onebot_api_call_action("send_msg")

    assert "platform_send_attempted=true" in caplog.text
    assert "platform_send_succeeded=True" in caplog.text
    assert "platform_message_id_present=True" in caplog.text
    assert "response_bundle_id_hash=bundle-hash" in caplog.text
    assert "event_id_hash=event-hash" in caplog.text
    assert "secret-id" not in caplog.text


@pytest.mark.asyncio
async def test_raw_onebot_api_cannot_bypass_global_deny(monkeypatch) -> None:
    """Test that adapter and terminal transport calls are guarded before I/O."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    raw_wsr_call_action = AsyncMock()
    raw_http_call_action = AsyncMock()
    monkeypatch.setattr(WebSocketReverseApi, "call_action", raw_wsr_call_action)
    monkeypatch.setattr(HttpApi, "call_action", raw_http_call_action)
    adapter = AiocqhttpAdapter(
        {
            "id": "test-aiocqhttp",
            "ws_reverse_host": "127.0.0.1",
            "ws_reverse_port": 6199,
        },
        {},
        asyncio.Queue(),
    )
    with pytest.raises(GlobalOutboundDeniedError):
        await adapter.bot.api.call_action("send_msg")
    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._bot._api._wsr_api.call_action("send_msg")
    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._bot._api._http_api.call_action("send_group_msg")

    assert not hasattr(adapter, "_raw_onebot_wsr_call_action")
    assert not hasattr(adapter, "_raw_onebot_http_call_action")
    raw_wsr_call_action.assert_not_awaited()
    raw_http_call_action.assert_not_awaited()


@pytest.mark.asyncio
async def test_raw_reverse_websocket_send_cannot_bypass_global_deny(
    monkeypatch,
) -> None:
    """Test that Context-exposed adapter sockets deny Action frames before I/O."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    raw_websocket = AsyncMock()
    raw_websocket.send = AsyncMock()
    raw_websocket.close = AsyncMock()
    adapter = AiocqhttpAdapter(
        {
            "id": "test-aiocqhttp",
            "ws_reverse_host": "127.0.0.1",
            "ws_reverse_port": 6199,
        },
        {},
        asyncio.Queue(),
    )
    adapter._bot._wsr_api_clients["current"] = raw_websocket
    socket = adapter._bot._wsr_api_clients["current"]

    with pytest.raises(GlobalOutboundDeniedError):
        await socket.send('{"action":"send_msg","params":{}}')
    with pytest.raises(GlobalOutboundDeniedError):
        await socket.send('{"action":"unclassified_side_effect","params":{}}')

    raw_websocket.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_reverse_websocket_protocol_frame_bypasses_user_visible_guard(
    monkeypatch, caplog
) -> None:
    """Protocol acknowledgements use the raw socket without Action policy."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "0")
    monkeypatch.setattr(
        "astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter.get_agent_outbound_audit_hashes",
        lambda: ("event-hash", "bundle-hash"),
    )
    raw_websocket = AsyncMock()
    raw_websocket.send = AsyncMock()
    raw_websocket.close = AsyncMock()
    adapter = AiocqhttpAdapter(
        {
            "id": "test-aiocqhttp",
            "ws_reverse_host": "127.0.0.1",
            "ws_reverse_port": 6199,
        },
        {},
        asyncio.Queue(),
    )
    adapter._bot._wsr_api_clients["current"] = raw_websocket
    socket = adapter._bot._wsr_api_clients["current"]
    payload = '{"echo":{"seq":1},"status":"ok","retcode":0}'

    with caplog.at_level(logging.INFO):
        await socket.send(payload)

    raw_websocket.send.assert_awaited_once_with(payload)
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 0
    assert "platform_send_attempted=true" not in caplog.text


@pytest.mark.asyncio
async def test_reverse_websocket_binary_action_frame_cannot_bypass_guard(
    monkeypatch,
) -> None:
    """Binary JSON Action frames are rejected before raw socket I/O."""
    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "0")
    raw_websocket = AsyncMock()
    raw_websocket.send = AsyncMock()
    raw_websocket.close = AsyncMock()
    adapter = AiocqhttpAdapter(
        {
            "id": "test-aiocqhttp",
            "ws_reverse_host": "127.0.0.1",
            "ws_reverse_port": 6199,
        },
        {},
        asyncio.Queue(),
    )
    adapter._bot._wsr_api_clients["current"] = raw_websocket

    with pytest.raises(GlobalOutboundDeniedError):
        await adapter._bot._wsr_api_clients["current"].send(
            b'{"action":"send_msg","params":{}}'
        )
    raw_websocket.send.assert_not_awaited()
