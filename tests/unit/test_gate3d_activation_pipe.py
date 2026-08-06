"""Offline schema and local-only boundary tests for the Gate 3D named pipe."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from astrbot.core.agent.canary_activation import (
    CANARY_MESSAGE_SAFE_HASH,
    ActivationReason,
)
from astrbot.core.agent.canary_activation_pipe import (
    MAX_REQUEST_BYTES,
    PIPE_PREFIX,
    CanaryActivationPipe,
    PipeRequestError,
    decode_activation_request,
    pipe_name,
)


def _payload(**changes: object) -> bytes:
    """Build the one accepted local JSON envelope with no raw target or body."""

    values: dict[str, object] = {
        "authorization_id": "authorization-1",
        "nonce": "nonce-1",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
        "authorization_reference": "explicit-user-authorization",
        "runtime_fingerprint": "a" * 64,
        "source_fingerprint": "b" * 64,
        "config_fingerprint": "c" * 64,
        "target_alias": "qq_canary_group_01",
        "target_last4": "8565",
        "message_safe_hash": CANARY_MESSAGE_SAFE_HASH,
        "send_budget": 1,
        "retry_budget": 0,
        "timeout_seconds": 15,
    }
    values.update(changes)
    return json.dumps(values, separators=(",", ":")).encode("utf-8")


def test_pipe_name_is_local_windows_only_and_has_no_network_address() -> None:
    """The derived name is a local Windows named-pipe path, not a TCP address."""

    name = pipe_name("a" * 64)
    assert name.startswith(PIPE_PREFIX)
    assert "http" not in name.lower()
    assert "://" not in name


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        b"{}",
        _payload(target="forbidden"),
        _payload(message="forbidden"),
        _payload(adapter="forbidden"),
        _payload(target_alias="different"),
        _payload(message_safe_hash="0" * 64),
        b"x" * (MAX_REQUEST_BYTES + 1),
    ],
)
def test_fixed_schema_rejects_arbitrary_route_or_payload_fields(payload: bytes) -> None:
    """No client can select a target, body, adapter, or delivery feature."""

    with pytest.raises(PipeRequestError):
        decode_activation_request(payload)


def test_fixed_schema_accepts_only_the_frozen_values() -> None:
    """A well-formed request retains only the frozen alias and hash binding."""

    decoded = decode_activation_request(_payload())

    assert decoded.target_alias == "qq_canary_group_01"
    assert decoded.target_last4 == "8565"
    assert decoded.message_safe_hash == CANARY_MESSAGE_SAFE_HASH


@pytest.mark.asyncio
async def test_pipe_payload_rejection_never_calls_activation_service() -> None:
    """Malformed local input is denied before any state or delivery operation."""

    class NeverCalledService:
        async def activate(self, request):
            raise AssertionError(f"unexpected activation: {request}")

    pipe = CanaryActivationPipe(NeverCalledService(), "a" * 64)  # type: ignore[arg-type]
    response = await pipe.handle_payload(_payload(streaming=True))

    assert response.reason is ActivationReason.INVALID_REQUEST


@pytest.mark.asyncio
async def test_closed_pipe_never_reaches_activation_service() -> None:
    """Lifecycle invalidation prevents a later local payload from activating."""

    class NeverCalledService:
        async def activate(self, request):
            raise AssertionError(f"unexpected activation: {request}")

    pipe = CanaryActivationPipe(NeverCalledService(), "a" * 64)  # type: ignore[arg-type]
    pipe.close()

    response = await pipe.handle_payload(_payload())

    assert response.reason is ActivationReason.DISABLED
    assert pipe.ready is False
