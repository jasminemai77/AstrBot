"""Tests for the in-memory Lite Gate B next-inbound permit."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from aiocqhttp.api_impl import HttpApi, WebSocketReverseApi

from astrbot.core.operations.gate_b_lite_one_shot import (
    GATE_B_FIXED_REPLY,
    GATE_B_LITE_ONE_SHOT_ENV,
    GateBLiteOneShotAuthority,
    gate_b_lite_enabled,
)
from astrbot.core.operations.global_outbound_deny import (
    GLOBAL_OUTBOUND_DENY_ENV,
    GlobalOutboundDeniedError,
    GlobalOutboundDenyPolicy,
)
from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_platform_adapter import (
    AiocqhttpAdapter,
)


def _enable_lite(monkeypatch) -> None:
    """Enable exactly the three explicit controls required for Gate B Lite."""

    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    monkeypatch.setenv(GATE_B_LITE_ONE_SHOT_ENV, "1")
    monkeypatch.setenv("ASTRBOT_GATE5B_COMPOSITION_ENABLED", "1")


def _group_text_event(*, message_id: int = 1, text: str = "test") -> dict:
    """Build an offline-only qualifying OneBot group text event."""

    return {
        "post_type": "message",
        "message_type": "group",
        "self_id": 10,
        "group_id": 20,
        "message_id": message_id,
        "message": [{"type": "text", "data": {"text": text}}],
    }


def _fixed_group_params() -> dict:
    """Return the exact fixed reply parameters used by the terminal Action."""

    return {
        "group_id": 20,
        "message": [{"type": "text", "data": {"text": GATE_B_FIXED_REPLY}}],
    }


def test_lite_requires_all_three_controls(monkeypatch) -> None:
    """Test that missing, zero, or invalid controls cannot arm a permit."""

    _enable_lite(monkeypatch)
    assert gate_b_lite_enabled() is True
    monkeypatch.setenv(GATE_B_LITE_ONE_SHOT_ENV, "0")
    assert gate_b_lite_enabled() is False
    monkeypatch.setenv(GATE_B_LITE_ONE_SHOT_ENV, "invalid")
    assert gate_b_lite_enabled() is False
    monkeypatch.delenv("ASTRBOT_GATE5B_COMPOSITION_ENABLED")
    assert gate_b_lite_enabled() is False


def test_no_lite_permit_preserves_global_deny(monkeypatch) -> None:
    """Test that global denial remains final when Lite is not explicitly enabled."""

    monkeypatch.setenv(GLOBAL_OUTBOUND_DENY_ENV, "1")
    policy = GlobalOutboundDenyPolicy()

    with pytest.raises(GlobalOutboundDeniedError):
        policy.authorize("send_group_msg", params=_fixed_group_params())

    assert policy.snapshot().network_send_call_count == 0


def test_first_qualifying_event_binds_one_exact_reply(monkeypatch) -> None:
    """Test that only the first normal text can claim one fixed original-session reply."""

    _enable_lite(monkeypatch)
    authority = GateBLiteOneShotAuthority("current-run")
    policy = GlobalOutboundDenyPolicy(authority)
    non_text = _group_text_event()
    non_text["message"] = [{"type": "image", "data": {}}]

    with authority.bind_first_qualifying_event(non_text) as owns_event:
        assert owns_event is False
    with authority.bind_first_qualifying_event(_group_text_event()) as owns_event:
        assert owns_event is True
        policy.authorize("send_group_msg", params=_fixed_group_params())
        policy.record_network_send_call(policy.classify("send_group_msg"))
        policy.complete_one_shot_action(True)
        with pytest.raises(GlobalOutboundDeniedError):
            policy.authorize("send_group_msg", params=_fixed_group_params())

    receipt = authority.receipt
    assert receipt is not None
    assert receipt.network_call_count == 1
    assert receipt.terminal_status == "ONE_SHOT_SEND_CONFIRMED"
    assert policy.snapshot().network_send_call_count == 1


@pytest.mark.parametrize(
    ("action", "params"),
    [
        (
            "send_private_msg",
            {"user_id": 20, "message": _fixed_group_params()["message"]},
        ),
        (
            "send_group_msg",
            {"group_id": 21, "message": _fixed_group_params()["message"]},
        ),
        (
            "send_group_msg",
            {
                "group_id": 20,
                "message": [{"type": "text", "data": {"text": "changed"}}],
            },
        ),
        ("send_group_forward_msg", {"group_id": 20, "messages": []}),
        ("set_group_ban", {"group_id": 20, "user_id": 21}),
    ],
)
def test_lite_rejects_wrong_session_content_or_action(
    monkeypatch, action, params
) -> None:
    """Test that every mismatch stays denied before a network call."""

    _enable_lite(monkeypatch)
    authority = GateBLiteOneShotAuthority("current-run")
    policy = GlobalOutboundDenyPolicy(authority)

    with authority.bind_first_qualifying_event(_group_text_event()) as owns_event:
        assert owns_event is True
        with pytest.raises(GlobalOutboundDeniedError):
            policy.authorize(action, params=params)

    assert policy.snapshot().network_send_call_count == 0


def test_lite_expires_without_consuming_a_network_budget(monkeypatch) -> None:
    """Test that the fixed short TTL closes the unclaimed permit fail-closed."""

    _enable_lite(monkeypatch)
    authority = GateBLiteOneShotAuthority("current-run")
    authority._expires_at = 0
    policy = GlobalOutboundDenyPolicy(authority)

    with authority.bind_first_qualifying_event(_group_text_event()) as owns_event:
        assert owns_event is False
    with pytest.raises(GlobalOutboundDeniedError):
        policy.authorize("send_group_msg", params=_fixed_group_params())

    assert policy.snapshot().network_send_call_count == 0


def test_new_authority_cannot_reuse_a_previous_process_permit(monkeypatch) -> None:
    """Test that process-local permits do not survive an authority replacement."""

    _enable_lite(monkeypatch)
    old_authority = GateBLiteOneShotAuthority("old-run")
    new_policy = GlobalOutboundDenyPolicy(GateBLiteOneShotAuthority("new-run"))

    with old_authority.bind_first_qualifying_event(_group_text_event()) as owns_event:
        assert owns_event is True
        with pytest.raises(GlobalOutboundDeniedError):
            new_policy.authorize("send_group_msg", params=_fixed_group_params())

    assert new_policy.snapshot().network_send_call_count == 0


@pytest.mark.asyncio
async def test_adapter_handles_only_first_qualifying_event_once(monkeypatch) -> None:
    """Test that the production adapter path reaches one mocked terminal Action."""

    _enable_lite(monkeypatch)
    raw_wsr_call_action = AsyncMock(return_value={"status": "ok", "retcode": 0})
    monkeypatch.setattr(WebSocketReverseApi, "call_action", raw_wsr_call_action)
    monkeypatch.setattr(HttpApi, "call_action", AsyncMock())
    adapter = AiocqhttpAdapter(
        {"id": "test-aiocqhttp", "ws_reverse_host": "127.0.0.1", "ws_reverse_port": 1},
        {},
        asyncio.Queue(),
    )

    assert await adapter._handle_gate_b_lite_one_shot(_group_text_event()) is True
    assert (
        await adapter._handle_gate_b_lite_one_shot(_group_text_event(message_id=2))
        is False
    )
    raw_wsr_call_action.assert_awaited_once()
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 1
    assert adapter.gate_b_lite_authority is not None
    assert adapter.gate_b_lite_authority.receipt is not None


@pytest.mark.asyncio
async def test_concurrent_qualifying_events_produce_one_network_call(
    monkeypatch,
) -> None:
    """Test that concurrent inbound callbacks cannot claim more than one send."""

    _enable_lite(monkeypatch)
    raw_wsr_call_action = AsyncMock(return_value={"status": "ok", "retcode": 0})
    monkeypatch.setattr(WebSocketReverseApi, "call_action", raw_wsr_call_action)
    monkeypatch.setattr(HttpApi, "call_action", AsyncMock())
    adapter = AiocqhttpAdapter(
        {"id": "test-aiocqhttp", "ws_reverse_host": "127.0.0.1", "ws_reverse_port": 1},
        {},
        asyncio.Queue(),
    )

    results = await asyncio.gather(
        adapter._handle_gate_b_lite_one_shot(_group_text_event(message_id=1)),
        adapter._handle_gate_b_lite_one_shot(_group_text_event(message_id=2)),
    )

    assert results.count(True) == 1
    raw_wsr_call_action.assert_awaited_once()
    assert adapter.global_outbound_deny_policy.snapshot().network_send_call_count == 1


@pytest.mark.asyncio
async def test_terminal_failure_closes_permit_without_retry(
    monkeypatch, caplog
) -> None:
    """Test that one raw failure has one terminal receipt and no retry path."""

    _enable_lite(monkeypatch)
    raw_wsr_call_action = AsyncMock(side_effect=RuntimeError("test-secret"))
    monkeypatch.setattr(WebSocketReverseApi, "call_action", raw_wsr_call_action)
    monkeypatch.setattr(HttpApi, "call_action", AsyncMock())
    adapter = AiocqhttpAdapter(
        {"id": "test-aiocqhttp", "ws_reverse_host": "127.0.0.1", "ws_reverse_port": 1},
        {},
        asyncio.Queue(),
    )

    assert await adapter._handle_gate_b_lite_one_shot(_group_text_event()) is True
    raw_wsr_call_action.assert_awaited_once()
    assert adapter.gate_b_lite_authority is not None
    receipt = adapter.gate_b_lite_authority.receipt
    assert receipt is not None
    assert receipt.terminal_status == "ONE_SHOT_SEND_FAILED_NO_RETRY"
    assert "test-secret" not in caplog.text


@pytest.mark.asyncio
async def test_terminal_failed_action_result_closes_permit_without_retry(
    monkeypatch,
) -> None:
    """Test that an explicit failed OneBot Action result is terminal, not a retry."""

    _enable_lite(monkeypatch)
    raw_wsr_call_action = AsyncMock(return_value={"status": "failed", "retcode": 1})
    monkeypatch.setattr(WebSocketReverseApi, "call_action", raw_wsr_call_action)
    monkeypatch.setattr(HttpApi, "call_action", AsyncMock())
    adapter = AiocqhttpAdapter(
        {"id": "test-aiocqhttp", "ws_reverse_host": "127.0.0.1", "ws_reverse_port": 1},
        {},
        asyncio.Queue(),
    )

    assert await adapter._handle_gate_b_lite_one_shot(_group_text_event()) is True
    raw_wsr_call_action.assert_awaited_once()
    assert adapter.gate_b_lite_authority is not None
    receipt = adapter.gate_b_lite_authority.receipt
    assert receipt is not None
    assert receipt.terminal_status == "ONE_SHOT_SEND_FAILED_NO_RETRY"
