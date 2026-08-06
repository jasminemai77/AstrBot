"""Structural offline checks for the sole Gate 3D authorization coordinator."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from astrbot.core.agent.canary_activation import (
    ActivationState,
    ActivationStateError,
    AuthorizationCoordinator,
    CanaryFileActivationRequest,
)
from astrbot.core.agent.canary_activation_file import CanaryActivationFileTransport


def _manifest() -> dict[str, object]:
    """Build one redacted, current fake manifest without platform I/O."""

    return {
        "pid": os.getpid(),
        "runtime_fingerprint": "runtime",
        "source_fingerprint": "source",
        "config_fingerprint": "config",
        "platform_instance_identity_hash": "platform",
        "activation_nonce": "nonce",
        "target_safe_hash": "target",
        "message_safe_hash": "message",
        "expires_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
        "send_budget": 1,
        "retry_budget": 0,
        "timeout_seconds": 15,
    }


def _request(request_id: str) -> CanaryFileActivationRequest:
    """Build the fixed file request corresponding to the fake manifest."""

    now = datetime.now(UTC)
    return CanaryFileActivationRequest(
        1,
        request_id,
        os.getpid(),
        "nonce",
        "runtime",
        "source",
        "config",
        now,
        now + timedelta(seconds=30),
    )


def _live() -> dict[str, object]:
    """Return all live bindings required in the locked claim boundary."""

    return {
        "runtime_pid": os.getpid(),
        "runtime_fingerprint": "runtime",
        "source_fingerprint": "source",
        "config_fingerprint": "config",
        "platform_instance_identity_hash": "platform",
        "ready_nonce_hash": hashlib.sha256(b"nonce").hexdigest(),
        "platform_connected": True,
        "sender_binding_current": True,
    }


def test_production_claim_has_one_entrypoint_and_no_repo_local_state() -> None:
    """Keep authority and state location mechanically constrained in production."""

    source = inspect.getsource(AuthorizationCoordinator)
    assert source.count("def claim_one_shot(") == 1
    assert "def claim(" not in source
    assert "def claim_file_transport(" not in source
    production = Path("astrbot/core").rglob("*.py")
    assert all(
        "data/runtime/gate3d" not in path.read_text(encoding="utf-8")
        for path in production
    )


@pytest.mark.parametrize(
    "field",
    [
        "platform_connected",
        "sender_binding_current",
        "platform_instance_identity_hash",
        "ready_nonce_hash",
        "runtime_fingerprint",
        "config_fingerprint",
    ],
)
def test_claim_rejects_live_binding_drift_before_budget_consumption(
    tmp_path: Path, field: str
) -> None:
    """Reject every pre-claim live binding drift without any delivery boundary."""

    coordinator = AuthorizationCoordinator(tmp_path / "authorization-state.json")
    manifest = _manifest()
    request_id = coordinator.arm_one_shot_canary(manifest)
    live = _live()
    live[field] = (
        False
        if field in {"platform_connected", "sender_binding_current"}
        else "changed"
    )

    with pytest.raises(ActivationStateError):
        coordinator.claim_one_shot(_request(request_id), manifest, live)

    snapshot = coordinator.snapshot()
    assert snapshot["state"] == ActivationState.ARMED.value
    assert snapshot["budget_remaining"] == 1


def test_claim_is_one_shot_under_competing_offline_tasks(tmp_path: Path) -> None:
    """Ensure exactly one local contender can consume the durable budget."""

    coordinator = AuthorizationCoordinator(tmp_path / "authorization-state.json")
    manifest = _manifest()
    request = _request(coordinator.arm_one_shot_canary(manifest))
    successes = 0

    async def contender() -> None:
        nonlocal successes
        try:
            coordinator.claim_one_shot(request, manifest, _live())
        except ActivationStateError:
            return
        successes += 1

    async def run_contenders() -> None:
        """Run two local contenders without creating a platform task."""

        await asyncio.gather(contender(), contender())

    asyncio.run(run_contenders())
    assert successes == 1
    assert coordinator.snapshot()["budget_remaining"] == 0


def test_recovery_persists_invalidated_and_unknown_terminal_states(
    tmp_path: Path,
) -> None:
    """Persist startup recovery outcomes and retain permanent budget consumption."""

    coordinator = AuthorizationCoordinator(tmp_path / "authorization-state.json")
    manifest = _manifest()
    request = _request(coordinator.arm_one_shot_canary(manifest))
    coordinator.recover_on_startup()
    assert coordinator.snapshot()["state"] == ActivationState.INVALIDATED.value
    assert coordinator.snapshot()["budget_remaining"] == 0

    request = _request(coordinator.arm_one_shot_canary(manifest))
    coordinator.claim_one_shot(request, manifest, _live())
    coordinator.recover_on_startup()
    snapshot = coordinator.snapshot()
    assert snapshot["state"] == ActivationState.TERMINAL.value
    assert snapshot["terminal_outcome"] == "UNKNOWN"
    assert snapshot["budget_remaining"] == 0


def test_terminal_history_is_immutable_before_a_fresh_authorization(
    tmp_path: Path,
) -> None:
    """Keep a terminal authorization immutable while allowing a new current one."""

    coordinator = AuthorizationCoordinator(tmp_path / "authorization-state.json")
    manifest = _manifest()
    request_id = coordinator.arm_one_shot_canary(manifest)
    coordinator.claim_one_shot(_request(request_id), manifest, _live())
    coordinator.transition(ActivationState.TERMINAL, "CONFIRMED")
    old_state = coordinator.snapshot()
    old_bytes = coordinator.state_path.read_bytes()

    coordinator.arm_one_shot_canary(manifest)

    archived = (
        coordinator.state_path.parent
        / "authorization-history"
        / f"{old_state['request_hash']}.json"
    )
    assert archived.read_bytes() == old_bytes
    assert coordinator.snapshot()["state"] == ActivationState.ARMED.value


def test_malformed_state_recovery_persists_invalidated_fail_closed(
    tmp_path: Path,
) -> None:
    """Persist INVALIDATED state instead of silently accepting malformed history."""

    coordinator = AuthorizationCoordinator(tmp_path / "authorization-state.json")
    coordinator.state_path.write_text("not-json", encoding="utf-8")

    coordinator.recover_on_startup()

    snapshot = coordinator.snapshot()
    assert snapshot["state"] == ActivationState.INVALIDATED.value
    assert snapshot["budget_remaining"] == 0
    assert snapshot["terminal_outcome"] == "INVALIDATED"


def test_receipt_exclusive_create_is_idempotent_and_conflict_fails_closed(
    tmp_path: Path,
) -> None:
    """Never overwrite an existing request receipt in isolated local storage."""

    transport = CanaryActivationFileTransport.__new__(CanaryActivationFileTransport)
    transport.receipts_dir = tmp_path / "receipts"
    transport.receipts_dir.mkdir()
    receipt = transport.receipts_dir / "request.json"
    payload = {"reason": "DISABLED", "state": ""}
    assert transport._write_receipt_exclusive(receipt, payload) is True
    assert transport._write_receipt_exclusive(receipt, payload) is True
    with pytest.raises(Exception, match="RECEIPT_CONFLICT_FAIL_CLOSED"):
        transport._write_receipt_exclusive(receipt, {"reason": "ACCEPTED"})
    assert receipt.read_text(encoding="utf-8") == '{"reason":"DISABLED","state":""}'
