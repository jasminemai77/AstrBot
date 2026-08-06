"""Offline tests for the lifecycle-owned Gate 3D file activation transport."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from astrbot.core.agent.canary_activation import (
    ActivationReason,
    ActivationState,
    CanaryActivationPolicy,
    CanaryActivationService,
    CanaryActivationStateStore,
)
from astrbot.core.agent.canary_activation_file import (
    CanaryActivationFileTransport,
    FileTransportStartFailure,
)
from astrbot.core.agent.readiness_preflight import ReadinessVerdict
from astrbot.core.agent.terminal_delivery import (
    TerminalDeliveryResult,
    TerminalDeliveryResultStatus,
)


class _RuntimePath:
    """Minimal production-shaped owner with no platform or network operation."""

    runtime_fingerprint = "runtime-fingerprint"
    source_fingerprint = "source-fingerprint"
    config_fingerprint = "config-fingerprint"
    target = "private-target-8565"
    injected_sender = type("Sender", (), {"_platform_identity": 17})()

    def current_runtime_fingerprint(self) -> str:
        """Return the current in-memory fake runtime fingerprint."""

        return self.runtime_fingerprint

    def current_config_fingerprint(self) -> str:
        """Return the current in-memory fake configuration fingerprint."""

        return self.config_fingerprint

    def current_target(self) -> str:
        """Return the current fake private target without any external lookup."""

        return self.target

    def current_platform_instance_hash(self) -> str:
        """Return the same redacted platform identity used by the manifest."""

        return hashlib.sha256(b"17").hexdigest()

    def sender_binding_current(self) -> bool:
        """Expose one connected fake sender without any platform operation."""

        return True

    def current_claim_bindings(self) -> dict[str, object]:
        """Return the live test bindings checked by the real coordinator."""

        return {
            "runtime_pid": os.getpid(),
            "runtime_fingerprint": self.runtime_fingerprint,
            "source_fingerprint": self.source_fingerprint,
            "config_fingerprint": self.config_fingerprint,
            "platform_instance_identity_hash": self.current_platform_instance_hash(),
            "platform_connected": True,
            "sender_binding_current": True,
        }


def _request_from_manifest(
    transport: CanaryActivationFileTransport,
) -> dict[str, object]:
    """Create the only allowed external request schema from a test manifest."""

    manifest = transport._manifest
    assert manifest is not None
    now = datetime.now(UTC)
    return {
        "schema_version": 1,
        "request_id": getattr(transport, "_test_request_id", "unarmed"),
        "pid": manifest["pid"],
        "readiness_nonce": manifest["activation_nonce"],
        "runtime_fingerprint": manifest["runtime_fingerprint"],
        "source_fingerprint": manifest["source_fingerprint"],
        "config_fingerprint": manifest["config_fingerprint"],
        "requested_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=1)).isoformat(),
    }


async def _stop_worker(transport: CanaryActivationFileTransport) -> None:
    """Pause the polling task so a test can deterministically claim a request."""

    assert transport._task is not None
    transport._task.cancel()
    await asyncio.gather(transport._task, return_exceptions=True)
    transport._task = None


async def _transport(
    tmp_path: Path, *, authorized: bool = True, policy_enabled: bool | None = None
) -> tuple[CanaryActivationFileTransport, CanaryActivationStateStore, list[str]]:
    """Build a real service and file transport against isolated test storage."""

    calls: list[str] = []

    def readiness(_request):
        return type(
            "Ready",
            (),
            {"verdict": ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY},
        )()

    async def delivery(_request):
        calls.append("delivery")
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.CONFIRMED, "safe-hash", (), (), ()
        )

    store = CanaryActivationStateStore(tmp_path / "state.json")
    runtime_path = _RuntimePath()
    transport_holder: dict[str, CanaryActivationFileTransport] = {}
    service = CanaryActivationService(
        CanaryActivationPolicy(
            authorized if policy_enabled is None else policy_enabled,
            "runtime-fingerprint",
            "source-fingerprint",
            "config-fingerprint",
        ),
        store,
        readiness,
        delivery,
        binding_lock=asyncio.Lock(),
        live_bindings_supplier=runtime_path.current_claim_bindings,
        manifest_supplier=lambda: transport_holder["transport"].current_manifest(),
    )
    transport = CanaryActivationFileTransport(
        service,
        runtime_path,
        runtime_dir=tmp_path / "runtime" / "gate3d",
        acl_setter=lambda _directory: True,
    )
    transport_holder["transport"] = transport
    assert await transport.start() is True
    if authorized:
        manifest = transport._manifest
        assert manifest is not None
        transport._test_request_id = store.arm_one_shot_canary(manifest)
    await _stop_worker(transport)
    return transport, store, calls


def _publish(
    transport: CanaryActivationFileTransport, payload: dict[str, object]
) -> None:
    """Publish a request with the required temporary-file and atomic rename flow."""

    transport.request_tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(transport.request_tmp_path, transport.request_path)


@pytest.mark.asyncio
async def test_ready_manifest_is_atomic_redacted_and_does_not_send(
    tmp_path: Path,
) -> None:
    """Readiness creation emits no target, credential, or delivery operation."""

    transport, _store, calls = await _transport(tmp_path)
    manifest = json.loads(transport.ready_path.read_text(encoding="utf-8"))

    assert transport.ready is True
    assert calls == []
    assert manifest["send_budget"] == 1
    assert manifest["retry_budget"] == 0
    assert manifest["timeout_seconds"] == 15
    assert set(manifest) >= {"target_safe_hash", "message_safe_hash"}
    assert "private-target-8565" not in transport.ready_path.read_text(encoding="utf-8")
    await transport.close()


@pytest.mark.asyncio
async def test_missing_authorization_rejects_without_delivery(tmp_path: Path) -> None:
    """A complete request remains disabled while the service is unauthorized."""

    transport, _store, calls = await _transport(tmp_path, authorized=False)
    _publish(transport, _request_from_manifest(transport))

    assert await transport.process_once() is True
    receipt = json.loads(transport.receipt_path.read_text(encoding="utf-8"))
    assert receipt["reason"] == ActivationReason.DISARMED.value
    assert transport.rejected_path.exists()
    assert calls == []
    await transport.close()


@pytest.mark.asyncio
async def test_runtime_arm_after_worker_start_claims_without_recomposition(
    tmp_path: Path,
) -> None:
    """A live worker reads a newly armed state without a Lifecycle restart."""

    transport, store, calls = await _transport(
        tmp_path, authorized=False, policy_enabled=True
    )
    manifest = transport._manifest
    assert manifest is not None
    request_id = store.arm_one_shot_canary(manifest)
    payload = _request_from_manifest(transport)
    payload["request_id"] = request_id
    _publish(transport, payload)

    assert await transport.process_once() is True
    assert calls == ["delivery"]
    snapshot = store.snapshot()
    assert snapshot["state"] == "TERMINAL"
    assert snapshot["budget_remaining"] == 0
    await transport.close()


@pytest.mark.asyncio
async def test_valid_request_claims_once_and_reaches_controlled_delivery(
    tmp_path: Path,
) -> None:
    """One valid file request consumes budget before exactly one fake delivery."""

    transport, store, calls = await _transport(tmp_path)
    payload = _request_from_manifest(transport)
    _publish(transport, payload)

    assert await transport.process_once() is True
    assert calls == ["delivery"]
    assert store.snapshot()["state"] == ActivationState.TERMINAL.value
    assert store.snapshot()["budget_remaining"] == 0
    assert transport.consumed_path.exists()
    assert (
        json.loads(transport.receipt_path.read_text(encoding="utf-8"))["reason"]
        == "ACCEPTED"
    )
    await transport.close()


@pytest.mark.asyncio
async def test_concurrent_claim_and_replay_only_deliver_once(tmp_path: Path) -> None:
    """Atomic request rename and durable budget stop concurrent and replay sends."""

    transport, _store, calls = await _transport(tmp_path)
    payload = _request_from_manifest(transport)
    _publish(transport, payload)

    outcomes = await asyncio.gather(transport.process_once(), transport.process_once())
    _publish(transport, payload)
    assert await transport.process_once() is True

    assert outcomes.count(True) == 1
    assert calls == ["delivery"]
    assert list(transport.requests_dir.glob("*.replay-rejected.*.json"))
    assert (
        json.loads(transport.receipt_path.read_text(encoding="utf-8"))["reason"]
        == "ACCEPTED"
    )
    await transport.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"pid": 1},
        {"readiness_nonce": "stale"},
        {"runtime_fingerprint": "stale"},
        {"source_fingerprint": "stale"},
        {"config_fingerprint": "stale"},
        {"expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()},
        {"target": "forbidden"},
    ],
)
async def test_stale_or_extended_request_fails_closed(
    tmp_path: Path, change: dict[str, object]
) -> None:
    """PID, nonce, binding, expiry, and extra delivery fields are all rejected."""

    transport, store, calls = await _transport(tmp_path)
    payload = _request_from_manifest(transport)
    payload.update(change)
    _publish(transport, payload)

    assert await transport.process_once() is True
    assert calls == []
    assert store.snapshot()["budget_remaining"] == 1
    assert transport.rejected_path.exists()
    await transport.close()


@pytest.mark.asyncio
async def test_current_runtime_or_target_drift_rejects_before_service(
    tmp_path: Path,
) -> None:
    """The live Runtime Path binding is rechecked before the one-shot claim."""

    transport, store, calls = await _transport(tmp_path)
    transport.runtime_path.target = "drifted-target"
    _publish(transport, _request_from_manifest(transport))

    assert await transport.process_once() is True
    assert calls == []
    assert store.snapshot()["budget_remaining"] == 1
    assert transport.rejected_path.exists()
    await transport.close()


@pytest.mark.asyncio
async def test_partial_or_malformed_request_never_reaches_service(
    tmp_path: Path,
) -> None:
    """A temporary or malformed file cannot become a controlled delivery request."""

    transport, store, calls = await _transport(tmp_path)
    transport.request_tmp_path.write_text("{", encoding="utf-8")
    assert await transport.process_once() is False
    os.replace(transport.request_tmp_path, transport.request_path)
    assert await transport.process_once() is True
    assert calls == []
    assert store.snapshot()["budget_remaining"] == 1
    await transport.close()


@pytest.mark.asyncio
async def test_worker_is_background_and_stop_cleans_only_current_files(
    tmp_path: Path,
) -> None:
    """Polling cannot block startup and stop retains the historical receipt."""

    transport, _store, _calls = await _transport(tmp_path)
    transport._task = asyncio.create_task(transport._run())
    transport._closed = False
    transport._replace_json(transport.receipt_path, {"reason": "DISABLED"})
    transport.request_path.write_text("{}", encoding="utf-8")

    assert transport.task_running is True
    await asyncio.wait_for(transport.close(), timeout=1)
    assert transport.ready_path.exists() is False
    assert transport.request_path.exists() is False
    assert transport.receipt_path.exists() is True


@pytest.mark.asyncio
async def test_worker_exception_fails_closed_without_delivery(tmp_path: Path) -> None:
    """A polling exception closes only the Gate 3D file entrypoint."""

    transport, _store, calls = await _transport(tmp_path)

    async def broken() -> None:
        raise RuntimeError("offline worker failure")

    transport._closed = False
    transport._task = asyncio.create_task(broken())
    transport._task.add_done_callback(transport._observe_task)
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert transport.ready is False
    assert transport.error == "RuntimeError"
    assert calls == []
    await transport.close()


@pytest.mark.asyncio
async def test_acl_failure_keeps_transport_closed_without_delivery(
    tmp_path: Path,
) -> None:
    """An ACL setup failure cannot block normal callers or open the transport."""

    transport, _store, calls = await _transport(tmp_path)
    await transport.close()
    closed = CanaryActivationFileTransport(
        transport.service,
        _RuntimePath(),
        runtime_dir=tmp_path / "acl-failure",
        acl_setter=lambda _directory: False,
    )

    assert await closed.start() is False
    assert closed.ready is False
    assert closed.task_running is False
    assert (
        closed.start_failure_reason
        == FileTransportStartFailure.RUNTIME_DIRECTORY_ACL_FAILED.value
    )
    assert calls == []


@pytest.mark.asyncio
async def test_directory_creation_failure_has_safe_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runtime directory error closes only File Transport startup."""

    transport, _store, calls = await _transport(tmp_path)
    await transport.close()
    failed = CanaryActivationFileTransport(
        transport.service,
        _RuntimePath(),
        runtime_dir=tmp_path / "directory-failure",
        acl_setter=lambda _directory: True,
    )

    def fail_mkdir(*_args, **_kwargs) -> None:
        raise PermissionError

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    assert await failed.start() is False
    assert (
        failed.start_failure_reason
        == FileTransportStartFailure.RUNTIME_DIRECTORY_CREATE_FAILED.value
    )
    assert failed.ready is False and failed.task_running is False and calls == []


@pytest.mark.asyncio
async def test_manifest_binding_and_write_failures_have_safe_reasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manifest construction, temporary write, and replace failures are distinct."""

    transport, _store, calls = await _transport(tmp_path)
    await transport.close()
    invalid_path = _RuntimePath()
    invalid_path.runtime_fingerprint = ""
    invalid = CanaryActivationFileTransport(
        transport.service,
        invalid_path,
        runtime_dir=tmp_path / "invalid-binding",
        acl_setter=lambda _directory: True,
    )
    assert await invalid.start() is False
    assert (
        invalid.start_failure_reason
        == FileTransportStartFailure.RUNTIME_BINDING_INVALID.value
    )

    class BrokenRuntimePath(_RuntimePath):
        @property
        def target(self) -> str:
            raise ValueError

    broken = CanaryActivationFileTransport(
        transport.service,
        BrokenRuntimePath(),
        runtime_dir=tmp_path / "manifest-build",
        acl_setter=lambda _directory: True,
    )
    assert await broken.start() is False
    assert (
        broken.start_failure_reason
        == FileTransportStartFailure.READINESS_BUILD_FAILED.value
    )

    temporary = CanaryActivationFileTransport(
        transport.service,
        _RuntimePath(),
        runtime_dir=tmp_path / "temporary-write",
        acl_setter=lambda _directory: True,
    )
    original_open = os.open

    def fail_open(path, flags, mode=0o777, *, dir_fd=None):
        if str(path).endswith(".tmp"):
            raise PermissionError
        return original_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", fail_open)
    assert await temporary.start() is False
    assert (
        temporary.start_failure_reason
        == FileTransportStartFailure.READINESS_TEMP_WRITE_FAILED.value
    )
    monkeypatch.setattr(os, "open", original_open)

    replacement = CanaryActivationFileTransport(
        transport.service,
        _RuntimePath(),
        runtime_dir=tmp_path / "atomic-replace",
        acl_setter=lambda _directory: True,
    )
    original_replace = os.replace

    def fail_replace(source, destination) -> None:
        if Path(destination).name == "ready.json":
            raise PermissionError
        original_replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_replace)
    assert await replacement.start() is False
    assert (
        replacement.start_failure_reason
        == FileTransportStartFailure.READINESS_ATOMIC_REPLACE_FAILED.value
    )
    assert calls == []


@pytest.mark.asyncio
async def test_worker_start_failure_revokes_manifest_with_safe_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker scheduling failure leaves no ready manifest or delivery call."""

    transport, _store, calls = await _transport(tmp_path)
    await transport.close()
    failed = CanaryActivationFileTransport(
        transport.service,
        _RuntimePath(),
        runtime_dir=tmp_path / "worker-failure",
        acl_setter=lambda _directory: True,
    )

    def fail_task(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(asyncio, "create_task", fail_task)
    assert await failed.start() is False
    assert (
        failed.start_failure_reason
        == FileTransportStartFailure.FILE_WORKER_START_FAILED.value
    )
    assert failed.ready_path.exists() is False
    assert calls == []
