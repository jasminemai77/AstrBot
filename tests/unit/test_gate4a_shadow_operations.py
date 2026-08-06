"""Focused Gate 4A tests for the SHADOW-before-platform safety boundary."""

from __future__ import annotations

from dataclasses import asdict

import pytest

from astrbot.core.operations.deployment_readiness import DeploymentReadinessChecker
from astrbot.core.operations.mode_controller import (
    OperationalMode,
    OperationalModeController,
)
from astrbot.core.operations.outbound_evidence import OutboundEvidenceRecorder
from astrbot.core.operations.runtime_health import RuntimeHealthSnapshot
from astrbot.core.operations.shadow_events import (
    PersistentShadowEventRecorder,
    invalidate_stopped_runtime_transients,
)
from astrbot.core.platform.frozen_canary_sender import FrozenCanarySender


@pytest.mark.parametrize(
    "mode",
    [OperationalMode.DISABLED, OperationalMode.SHADOW, OperationalMode.DRAINING],
)
def test_non_outbound_modes_deny_before_platform_call(mode: OperationalMode) -> None:
    """Every Gate 4A permitted mode denies a platform call pre-boundary."""

    decision = OperationalModeController(mode).authorize_outbound()

    assert decision.allowed is False
    assert decision.reason.startswith("DENIED_")


@pytest.mark.parametrize(
    "mode",
    [OperationalMode.CANARY_ARMED, OperationalMode.PRODUCTION],
)
def test_outbound_capable_modes_cannot_be_created_or_entered(
    mode: OperationalMode,
) -> None:
    """Gate 4A cannot enable a future sending mode through the controller."""

    with pytest.raises((PermissionError, ValueError)):
        OperationalModeController().transition(mode)


def test_shadow_evidence_contains_only_hashes_and_no_platform_start() -> None:
    """Rejected SHADOW evidence is redacted and explicitly pre-platform."""

    record = OutboundEvidenceRecorder().shadow_denied("offline-operation")

    assert record.decision == "DENIED_SHADOW"
    assert record.platform_call_state == "PLATFORM_CALL_NOT_STARTED"
    assert "offline-operation" not in repr(record)
    assert all(value for value in asdict(record).values())


@pytest.mark.asyncio
async def test_shadow_guard_blocks_frozen_sender_before_fake_platform_call() -> None:
    """The production sender cannot reach a platform while in SHADOW mode."""

    class Meta:
        id = "offline-platform"

    class Manager:
        def get_insts(self) -> list[object]:
            return [platform]

    class Platform:
        def meta(self) -> Meta:
            return Meta()

        async def send_by_session(self, _session: object, _message: object) -> None:
            self.calls += 1

    platform = Platform()
    platform.calls = 0
    sender = FrozenCanarySender(
        Manager(),
        platform,
        "fake-target",
        "runtime",
        "config",
        lambda: "fake-target",
        lambda: "runtime",
        lambda: "config",
    )

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            "astrbot.core.operations.shadow_events.record_persistent_shadow_event",
            lambda *_args: None,
        )
        with pytest.raises(PermissionError, match="DENIED_SHADOW"):
            await sender.send_once()

    assert platform.calls == 0


@pytest.mark.asyncio
async def test_shadow_evidence_failure_is_fail_closed_before_platform_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A redacted evidence failure cannot fall through to a platform call."""

    class Meta:
        id = "offline-platform"

    class Manager:
        def get_insts(self) -> list[object]:
            return [platform]

    class Platform:
        def meta(self) -> Meta:
            return Meta()

        async def send_by_session(self, _session: object, _message: object) -> None:
            self.calls += 1

    platform = Platform()
    platform.calls = 0
    sender = FrozenCanarySender(
        Manager(),
        platform,
        "fake-target",
        "runtime",
        "config",
        lambda: "fake-target",
        lambda: "runtime",
        lambda: "config",
    )

    def fail_evidence(_self: object, _operation: str) -> object:
        raise OSError("offline evidence sink unavailable")

    monkeypatch.setattr(OutboundEvidenceRecorder, "shadow_denied", fail_evidence)

    with pytest.raises(OSError, match="offline evidence sink unavailable"):
        await sender.send_once()

    assert platform.calls == 0


@pytest.mark.asyncio
async def test_persistent_shadow_event_failure_is_fail_closed_before_platform_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A persistent SHADOW evidence error cannot reach a fake platform."""

    class Meta:
        id = "offline-platform"

    class Manager:
        def get_insts(self) -> list[object]:
            return [platform]

    class Platform:
        def meta(self) -> Meta:
            return Meta()

        async def send_by_session(self, _session: object, _message: object) -> None:
            self.calls += 1

    platform = Platform()
    platform.calls = 0
    sender = FrozenCanarySender(
        Manager(),
        platform,
        "fake-target",
        "runtime",
        "config",
        lambda: "fake-target",
        lambda: "runtime",
        lambda: "config",
    )
    monkeypatch.setattr(
        "astrbot.core.operations.shadow_events.record_persistent_shadow_event",
        lambda *_args: (_ for _ in ()).throw(OSError("event persistence failed")),
    )

    with pytest.raises(OSError, match="event persistence failed"):
        await sender.send_once()

    assert platform.calls == 0


def test_deployment_check_is_read_only_and_permanently_no_go() -> None:
    """No healthy SHADOW snapshot can turn deployment into GO automatically."""

    snapshot = RuntimeHealthSnapshot(
        "SHADOW",
        "DEPLOYMENT_NO_GO",
        1,
        1,
        True,
        1,
        True,
        "READY",
        "READY",
        "DISARMED",
        0,
        0,
        0,
        True,
    )

    result = DeploymentReadinessChecker().check(snapshot)

    assert result.ready_for_deployment is False
    assert result.deployment_status == "DEPLOYMENT_NO_GO"
    assert result.blockers == ("DEPLOYMENT_NOT_AUTHORIZED",)


def test_persistent_shadow_events_are_redacted_append_only_and_bounded(
    tmp_path,
) -> None:
    """Persisted operations evidence rotates without retaining run plaintext."""

    recorder = PersistentShadowEventRecorder(tmp_path, maximum_events=1)
    recorder.record("RUNTIME_STARTED", "private-run-identity")
    event_path = tmp_path / "shadow-events.ndjson"
    first = event_path.read_text(encoding="utf-8")

    recorder.record("READY_MANIFEST_CREATED", "private-run-identity")

    assert "private-run-identity" not in first
    assert '"event":"RUNTIME_STARTED"' in first
    segment_path = tmp_path / "shadow-events.1.ndjson"
    assert '"event":"READY_MANIFEST_CREATED"' in segment_path.read_text(
        encoding="utf-8"
    )
    assert segment_path.exists()


def test_stopped_runtime_transient_cleanup_is_pid_bound(tmp_path, monkeypatch) -> None:
    """Only an exited runtime's own transient files can be invalidated."""

    ready_path = tmp_path / "ready.json"
    ready_path.write_text('{"pid":123}', encoding="utf-8")
    request_path = tmp_path / "activate.request.json"
    request_path.write_text('{"pid":123}', encoding="utf-8")
    monkeypatch.setattr(
        "astrbot.core.operations.shadow_events.resolve_gate3d_runtime_directory",
        lambda: tmp_path,
    )

    assert invalidate_stopped_runtime_transients(456) is False
    assert ready_path.exists()
    assert request_path.exists()
    assert invalidate_stopped_runtime_transients(123) is True
    assert not ready_path.exists()
    assert not request_path.exists()


@pytest.mark.parametrize("ready_payload", ["not-json", '{"pid":456}'])
def test_stopped_runtime_cleanup_leaves_unbound_state_untouched(
    tmp_path,
    monkeypatch,
    ready_payload: str,
) -> None:
    """Missing or stale binding fails closed without deleting any transient."""

    ready_path = tmp_path / "ready.json"
    ready_path.write_text(ready_payload, encoding="utf-8")
    request_path = tmp_path / "activate.request.json"
    request_path.write_text('{"pid":123}', encoding="utf-8")
    monkeypatch.setattr(
        "astrbot.core.operations.shadow_events.resolve_gate3d_runtime_directory",
        lambda: tmp_path,
    )

    assert invalidate_stopped_runtime_transients(123) is False
    assert ready_path.exists()
    assert request_path.exists()


def test_stopped_runtime_cleanup_rejects_mismatched_request_binding(
    tmp_path,
    monkeypatch,
) -> None:
    """A request for another runtime prevents every transient deletion."""

    ready_path = tmp_path / "ready.json"
    ready_path.write_text('{"pid":123}', encoding="utf-8")
    request_path = tmp_path / "activate.request.json"
    request_path.write_text('{"pid":456}', encoding="utf-8")
    monkeypatch.setattr(
        "astrbot.core.operations.shadow_events.resolve_gate3d_runtime_directory",
        lambda: tmp_path,
    )

    assert invalidate_stopped_runtime_transients(123) is False
    assert ready_path.exists()
    assert request_path.exists()


def test_stopped_runtime_cleanup_is_idempotent_only_when_no_transients_exist(
    tmp_path,
    monkeypatch,
) -> None:
    """An already-clean lifecycle stop succeeds without weakening state checks."""

    monkeypatch.setattr(
        "astrbot.core.operations.shadow_events.resolve_gate3d_runtime_directory",
        lambda: tmp_path,
    )

    assert invalidate_stopped_runtime_transients(123) is True
    (tmp_path / "activate.request.json").write_text('{"pid":123}', encoding="utf-8")
    assert invalidate_stopped_runtime_transients(123) is False


def test_persistent_shadow_events_fail_closed_without_secure_directory(
    tmp_path,
) -> None:
    """A missing secure directory does not create an unaudited event file."""

    with pytest.raises(OSError, match="secure SHADOW event directory"):
        PersistentShadowEventRecorder(tmp_path / "missing").record(
            "SHADOW_OUTBOUND_DENIED", "offline-run"
        )


def test_rollback_drill_returns_from_draining_to_shadow_without_outbound() -> None:
    """The internal rollback drill cannot make an outbound-capable transition."""

    controller = OperationalModeController()

    assert controller.transition(OperationalMode.DRAINING) is OperationalMode.DRAINING
    assert controller.authorize_outbound().allowed is False
    assert controller.transition(OperationalMode.SHADOW) is OperationalMode.SHADOW
    assert controller.authorize_outbound().reason == "DENIED_SHADOW"
