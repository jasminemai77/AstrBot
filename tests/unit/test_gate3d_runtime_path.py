"""Offline Gate 3D runtime-path contract tests with no platform operations."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from astrbot.core.agent.canary_activation import (
    ActivationReason,
    CanaryActivationRequest,
    CanaryActivationStateStore,
)
from astrbot.core.agent.canary_activation_file import CanaryActivationFileTransport
from astrbot.core.agent.canary_runtime_path import (
    CanaryActivationContext,
    CanaryRuntimePath,
    resolve_private_canary_target,
    runtime_fingerprint,
)
from astrbot.core.agent.claim_context import (
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliveryCandidate,
    DeliverySurface,
    ObserverStatus,
    RunIdentitySnapshot,
)
from astrbot.core.agent.readiness_preflight import (
    AdapterCapability,
    DeliveryRoute,
    FailureBudget,
    ReadinessLedger,
    ReadinessPolicy,
    ReadinessRequest,
    ReadinessVerdict,
    evaluate_readiness,
)
from astrbot.core.agent.terminal_delivery import (
    DeliveryBoundaryOutcome,
    DeliveryReceiptStatus,
    TerminalDeliveryComponent,
    TerminalDeliveryLedger,
    TerminalDeliveryRequest,
    TerminalDeliveryResultStatus,
    component_content_digest,
    execute_terminal_delivery,
)
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.platform.manager import PlatformManager
from astrbot.core.platform.platform import PlatformStatus

NOW = datetime(2026, 7, 28, tzinfo=UTC)


class _FakeFileTransport:
    """Offline file-transport double that cannot create a Pipe or send."""

    def __init__(self, _service, _path) -> None:
        self.ready = False
        self.task_running = False
        self.started = False

    async def start(self) -> bool:
        self.started = True
        self.ready = True
        self.task_running = True
        return True

    async def close(self) -> None:
        self.ready = False
        self.task_running = False


def _context(**changes: object) -> CanaryActivationContext:
    """Return a complete in-memory Canary context with no raw target."""

    values: dict[str, object] = {
        "authorization_id": "authorization",
        "nonce": "nonce",
        "runtime_fingerprint": "runtime",
        "source_fingerprint": "source",
        "config_fingerprint": "config",
        "authorization_evidence_reference": "user-evidence",
        "expires_at": datetime.now(UTC) + timedelta(minutes=1),
        "gate_3d_authorized": True,
    }
    values.update(changes)
    return CanaryActivationContext(**values)  # type: ignore[arg-type]


def _readiness_request(**changes: object) -> ReadinessRequest:
    """Build a pure readiness request matching the frozen test context."""

    values: dict[str, object] = {
        "run_id": "run",
        "input_id": "input",
        "adapter_id": "aiocqhttp",
        "target": "private-target-8565",
        "route": DeliveryRoute.TERMINAL,
        "runtime_fingerprint": "runtime",
        "config_fingerprint": "config",
        "capability": AdapterCapability(
            "aiocqhttp", frozenset({DeliveryRoute.TERMINAL})
        ),
    }
    values.update(changes)
    return ReadinessRequest(**values)  # type: ignore[arg-type]


def _policy() -> ReadinessPolicy:
    """Return the frozen pure SHADOW policy for a local fake runtime."""

    return ReadinessPolicy(
        frozenset({"aiocqhttp"}),
        frozenset({"private-target-8565"}),
        "runtime",
        "config",
        "SHADOW",
        "DEPLOYMENT_NO_GO",
        False,
    )


def test_canary_readiness_is_special_and_plain_activation_stays_rejected() -> None:
    """Normal SHADOW behavior remains closed while context enables only the special verdict."""

    plain = evaluate_readiness(
        _readiness_request(activation_requested=True),
        _policy(),
        FailureBudget(1),
        ReadinessLedger(),
    )
    canary = evaluate_readiness(
        _readiness_request(activation_requested=True, canary_context=_context()),
        _policy(),
        FailureBudget(1),
        ReadinessLedger(),
    )

    assert plain.verdict is ReadinessVerdict.NOT_READY
    assert canary.verdict is ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY
    assert canary.real_send_authorized is False


@pytest.mark.parametrize(
    "change",
    [
        {"gate_3d_authorized": False},
        {"kill_switch_engaged": True},
        {"config_fingerprint": "wrong"},
    ],
)
def test_invalid_canary_context_fails_closed(change: dict[str, object]) -> None:
    """Authorization, kill switch, and binding drift cannot produce Canary readiness."""

    result = evaluate_readiness(
        _readiness_request(
            activation_requested=True, canary_context=_context(**change)
        ),
        _policy(),
        FailureBudget(1),
        ReadinessLedger(),
    )

    assert result.verdict is ReadinessVerdict.NOT_READY


@pytest.mark.asyncio
async def test_canary_context_uses_only_injected_sender_and_existing_receipt() -> None:
    """The dedicated B2 path reaches a fake injected sender once and maps a receipt."""

    identity = RunIdentitySnapshot("trace", "run", "runtime", "binding")
    context = ClaimContext(
        1,
        identity,
        CompletionDecisionSnapshot("SATISFIED", "safe", ""),
        False,
        (),
        (),
        1,
    )
    candidate = DeliveryCandidate(
        "candidate",
        "binding",
        identity,
        DeliverySurface.TERMINAL_RESPONSE,
        (ClaimType.SAFE_NON_EXECUTIONAL,),
        component_content_digest("fixed"),
        None,
        None,
        1,
        True,
        True,
        True,
        "post_completion",
        ObserverStatus.MATCHED,
    )
    request = TerminalDeliveryRequest(
        candidate,
        context,
        "input",
        "private-target-8565",
        (TerminalDeliveryComponent("text", component_content_digest("fixed")),),
        canary_context=_context(),
    )
    calls = 0

    async def sender(_attempt):
        nonlocal calls
        calls += 1
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)

    result = await execute_terminal_delivery(
        request, TerminalDeliveryLedger(), canary_sender=sender
    )

    assert calls == 1
    assert result.status is TerminalDeliveryResultStatus.CONFIRMED
    assert result.receipts[-1].status is DeliveryReceiptStatus.CONFIRMED


@pytest.mark.asyncio
async def test_runtime_path_is_default_disabled_without_private_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lifecycle composition has no listener or platform action without authorization state."""

    monkeypatch.setenv("ASTRBOT_ROOT", str(tmp_path))
    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        object(),
    )

    assert await path.start() is False
    assert path.transport is None
    assert resolve_private_canary_target(path.config) == "1238565"


@pytest.mark.asyncio
async def test_file_transport_runs_in_background_without_authorizing_activation(
    tmp_path: Path,
) -> None:
    """A missing authorization state cannot block file transport composition."""

    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        object(),
        injected_sender=object(),
        transport_factory=_FakeFileTransport,
        state_path=tmp_path / "missing-state.json",
    )

    assert await path.start() is True
    assert path.transport_task_running is True
    assert path.activation_transport_ready is True
    assert path.service.policy.enabled is True
    await path.close()
    assert path.transport is None
    assert path.transport_task_running is False
    assert path.enabled is False


@pytest.mark.asyncio
async def test_transport_factory_failure_keeps_runtime_path_fail_closed(
    tmp_path: Path,
) -> None:
    """A synchronous transport construction failure cannot interrupt startup."""

    def transport_factory(_service, _path):
        raise RuntimeError("offline transport setup failure")

    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        object(),
        injected_sender=object(),
        transport_factory=transport_factory,
        state_path=tmp_path / "missing-state.json",
    )

    assert await path.start() is False
    assert path.enabled is False
    assert path.transport is None


@pytest.mark.asyncio
async def test_transport_start_failure_closes_only_gate3d_entrypoint(
    tmp_path: Path,
) -> None:
    """A failed transport start cannot enable the Gate 3D entrypoint."""

    class FailedTransport(_FakeFileTransport):
        async def start(self) -> bool:
            return False

    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        object(),
        injected_sender=object(),
        transport_factory=FailedTransport,
        state_path=tmp_path / "missing-state.json",
    )

    assert await path.start() is False
    assert path.enabled is False
    assert path.activation_transport_ready is False


@pytest.mark.asyncio
async def test_runtime_path_composes_claim_readiness_guard_delivery_and_terminal(
    tmp_path: Path,
) -> None:
    """Exercise the production composition owner without a pipe or network."""

    state_path = tmp_path / "gate3d-state.json"
    source = "source"
    config = "config"
    runtime = runtime_fingerprint(source, config)
    request = CanaryActivationRequest(
        authorization_id="authorization",
        nonce="nonce",
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
        authorization_reference="user-evidence",
        runtime_fingerprint=runtime,
        source_fingerprint=source,
        config_fingerprint=config,
    )
    CanaryActivationStateStore(state_path).initialize(request)
    calls = 0
    budgets: list[int] = []

    class Sender:
        async def send_once(self):
            nonlocal calls
            calls += 1
            budgets.append(
                CanaryActivationStateStore(state_path).snapshot()["budget_remaining"]
            )

    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        object(),
        source_fingerprint=source,
        config_fingerprint=config,
        injected_sender=Sender(),
        state_path=state_path,
        transport_factory=_FakeFileTransport,
    )

    assert await path.start() is True
    receipt = await path.handle_one_shot_activation(request)

    assert receipt.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert receipt.state is None
    assert receipt.delivery_result is None
    assert calls == 0
    assert budgets == []
    assert CanaryActivationStateStore(state_path).snapshot()["state"] == "ARMED"

    replay = await path.handle_one_shot_activation(request)
    assert replay.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert calls == 0
    await path.close()


@pytest.mark.asyncio
async def test_lifecycle_composes_resolved_sender_and_invalidates_on_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise production lifecycle composition without a listener or network."""

    class Meta:
        name = "aiocqhttp"
        id = "fake-aiocqhttp"

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self) -> None:
            self.calls = 0
            self.bot = type(
                "Bot",
                (),
                {
                    "_wsr_api_clients": {"connected": object()},
                    "_wsr_event_clients": set(),
                },
            )()

        def meta(self):
            return Meta()

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    manager = PlatformManager.__new__(PlatformManager)
    platform = Platform()
    manager.platform_insts = [platform]
    config = {
        "platform_settings": {
            "enable_id_white_list": True,
            "id_whitelist": ["1238565"],
        }
    }
    monkeypatch.setattr(
        "astrbot.core.agent.canary_activation.resolve_gate3d_runtime_directory",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "gate3d",
    )
    preview = CanaryRuntimePath(config, manager)
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.astrbot_config = config
    lifecycle.platform_manager = manager
    lifecycle.canary_runtime_path = None
    lifecycle.canary_sender = None
    lifecycle.canary_activation_transport = None
    lifecycle.gate3d_runtime_rebind_task = None
    lifecycle._gate3d_runtime_generation = 0
    lifecycle._gate3d_failed_platform = None
    lifecycle._gate3d_rebind_state = ""
    transports: list[CanaryActivationFileTransport] = []

    def fake_transport_factory(service, path):
        transport = CanaryActivationFileTransport(
            service,
            path,
            runtime_dir=tmp_path / "runtime" / "gate3d",
            acl_setter=lambda _directory: True,
        )
        transports.append(transport)
        return transport

    lifecycle._create_gate3d_activation_transport = fake_transport_factory

    await lifecycle._compose_gate3d_runtime_path()

    path = lifecycle.canary_runtime_path
    sender = lifecycle.canary_sender
    assert path is not None and sender is not None and platform.calls == 0
    transport = lifecycle.canary_activation_transport
    assert transport is not None and transports == [transport]
    assert transport._task is not None
    transport._task.cancel()
    await asyncio.gather(transport._task, return_exceptions=True)
    transport._task = None
    manifest = transport._manifest
    assert manifest is not None
    request_id = CanaryActivationStateStore(preview.state_path).arm_one_shot_canary(
        manifest
    )
    now = datetime.now(UTC)
    payload = {
        "schema_version": 1,
        "request_id": request_id,
        "pid": manifest["pid"],
        "readiness_nonce": manifest["activation_nonce"],
        "runtime_fingerprint": manifest["runtime_fingerprint"],
        "source_fingerprint": manifest["source_fingerprint"],
        "config_fingerprint": manifest["config_fingerprint"],
        "requested_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=1)).isoformat(),
    }
    transport.request_tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(transport.request_tmp_path, transport.request_path)
    assert await transport.process_once() is True
    assert platform.calls == 0
    assert (
        CanaryActivationStateStore(preview.state_path).snapshot()["budget_remaining"]
        == 0
    )
    transport.request_tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(transport.request_tmp_path, transport.request_path)
    assert await transport.process_once() is True
    assert platform.calls == 0
    with pytest.raises((RuntimeError, PermissionError)):
        await sender.send_once()
    await lifecycle._close_gate3d_runtime_path()
    with pytest.raises((RuntimeError, PermissionError)):
        await sender.send_once()
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_lifecycle_rebinds_only_after_connection_and_revokes_on_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rebind the production path after OneBot connects without any send."""

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self, platform_id: str) -> None:
            self.calls = 0
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": platform_id})()
            self.bot = type(
                "Bot", (), {"_wsr_api_clients": {}, "_wsr_event_clients": set()}
            )()

        def meta(self):
            return self._meta

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    manager = PlatformManager.__new__(PlatformManager)
    platform = Platform("initial")
    manager.platform_insts = [platform]
    config = {
        "platform_settings": {
            "enable_id_white_list": True,
            "id_whitelist": ["1238565"],
        }
    }
    monkeypatch.setattr(
        "astrbot.core.agent.canary_activation.resolve_gate3d_runtime_directory",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "gate3d",
    )
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.astrbot_config = config
    lifecycle.platform_manager = manager
    lifecycle.canary_runtime_path = None
    lifecycle.canary_sender = None
    lifecycle.canary_activation_transport = None
    lifecycle.gate3d_runtime_rebind_task = None
    lifecycle._gate3d_runtime_generation = 0
    lifecycle._gate3d_failed_platform = None
    lifecycle._gate3d_rebind_state = ""
    transports: list[CanaryActivationFileTransport] = []

    def fake_transport_factory(service, path):
        transport = CanaryActivationFileTransport(
            service,
            path,
            runtime_dir=tmp_path / "runtime" / "gate3d",
            acl_setter=lambda _directory: True,
        )
        transports.append(transport)
        return transport

    lifecycle._create_gate3d_activation_transport = fake_transport_factory

    assert await lifecycle._ensure_gate3d_runtime_ready() is False
    assert lifecycle.canary_runtime_path is None
    assert not (tmp_path / "runtime" / "gate3d" / "ready.json").exists()
    assert platform.calls == 0

    platform.bot._wsr_api_clients["connected"] = object()
    assert await lifecycle._ensure_gate3d_runtime_ready() is True
    first_path = lifecycle.canary_runtime_path
    first_sender = lifecycle.canary_sender
    first_transport = lifecycle.canary_activation_transport
    assert first_path is not None and first_sender is not None
    assert first_transport is not None and first_transport.ready
    first_service = first_path.service
    first_manifest = dict(first_transport._manifest or {})
    assert len(transports) == 1 and platform.calls == 0

    assert await lifecycle._ensure_gate3d_runtime_ready() is True
    assert lifecycle.canary_runtime_path is first_path
    assert lifecycle.canary_sender is first_sender
    assert lifecycle.canary_activation_transport is first_transport
    assert len(transports) == 1 and platform.calls == 0

    platform.bot._wsr_api_clients.clear()
    assert await lifecycle._ensure_gate3d_runtime_ready() is False
    assert lifecycle.canary_runtime_path is None
    assert lifecycle.canary_sender is None
    assert lifecycle.canary_activation_transport is None
    assert not first_transport.ready_path.exists()
    assert first_service is not None and first_service._disabled is True
    assert platform.calls == 0

    platform.bot._wsr_api_clients["reconnected"] = object()
    assert await lifecycle._ensure_gate3d_runtime_ready() is True
    second_transport = lifecycle.canary_activation_transport
    assert second_transport is not None and second_transport.ready
    assert lifecycle.canary_sender is not first_sender
    assert second_transport._manifest is not None
    assert (
        second_transport._manifest["activation_nonce"]
        != first_manifest["activation_nonce"]
    )
    assert (
        second_transport._manifest["runtime_fingerprint"]
        != first_manifest["runtime_fingerprint"]
    )
    assert len(transports) == 2 and platform.calls == 0
    await lifecycle._close_gate3d_runtime_path()


@pytest.mark.asyncio
async def test_lifecycle_connection_callback_rebinds_and_watcher_replaces_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the production callback and lifecycle replacement observer."""

    class Bot:
        def __init__(self) -> None:
            self._wsr_api_clients = {}
            self._wsr_event_clients = set()
            self.callbacks = []

        def on_websocket_connection(self, callback):
            self.callbacks.append(callback)
            return callback

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self, platform_id: str) -> None:
            self.calls = 0
            self.bot = Bot()
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": platform_id})()

        def meta(self):
            return self._meta

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    manager = PlatformManager.__new__(PlatformManager)
    initial = Platform("initial")
    manager.platform_insts = [initial]
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.astrbot_config = {
        "platform_settings": {
            "enable_id_white_list": True,
            "id_whitelist": ["1238565"],
        }
    }
    lifecycle.platform_manager = manager
    lifecycle.canary_runtime_path = None
    lifecycle.canary_sender = None
    lifecycle.canary_activation_transport = None
    lifecycle.gate3d_runtime_rebind_task = None
    lifecycle._gate3d_runtime_rebind_event = asyncio.Event()
    lifecycle._gate3d_connection_callback_platforms = set()
    lifecycle._gate3d_runtime_generation = 0
    lifecycle._gate3d_failed_platform = None
    lifecycle._gate3d_rebind_state = ""
    monkeypatch.setattr(
        "astrbot.core.agent.canary_activation.resolve_gate3d_runtime_directory",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "gate3d",
    )
    lifecycle._create_gate3d_activation_transport = lambda service, path: (
        CanaryActivationFileTransport(
            service,
            path,
            runtime_dir=tmp_path / "runtime" / "gate3d",
            acl_setter=lambda _directory: True,
        )
    )
    lifecycle._register_gate3d_connection_callbacks()
    assert len(initial.bot.callbacks) == 1
    lifecycle.gate3d_runtime_rebind_task = asyncio.create_task(
        lifecycle._watch_gate3d_runtime_rebind()
    )
    await asyncio.sleep(0)
    assert lifecycle.canary_runtime_path is None

    initial.bot._wsr_api_clients["connected"] = object()
    initial.bot.callbacks[0](object())
    for _ in range(20):
        if lifecycle.canary_runtime_path is not None:
            break
        await asyncio.sleep(0.05)
    first_sender = lifecycle.canary_sender
    assert first_sender is not None and initial.calls == 0

    replacement = Platform("replacement")
    replacement.bot._wsr_api_clients["connected"] = object()
    manager.platform_insts = [replacement]
    for _ in range(20):
        if lifecycle.canary_sender is not first_sender:
            break
        await asyncio.sleep(0.05)
    assert lifecycle.canary_sender is not None
    assert lifecycle.canary_sender is not first_sender
    assert initial.calls == 0 and replacement.calls == 0
    await lifecycle._close_gate3d_runtime_path()


@pytest.mark.asyncio
async def test_lifecycle_connected_callback_reports_acl_start_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Reproduce STARTED to safe ACL failure through production composition."""

    class Bot:
        def __init__(self) -> None:
            self._wsr_api_clients = {}
            self._wsr_event_clients = set()
            self.callbacks = []

        def on_websocket_connection(self, callback):
            self.callbacks.append(callback)
            return callback

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self) -> None:
            self.calls = 0
            self.bot = Bot()
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": "platform"})()

        def meta(self):
            return self._meta

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    platform = Platform()
    manager = PlatformManager.__new__(PlatformManager)
    manager.platform_insts = [platform]
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.astrbot_config = {
        "platform_settings": {
            "enable_id_white_list": True,
            "id_whitelist": ["1238565"],
        }
    }
    lifecycle.platform_manager = manager
    lifecycle.canary_runtime_path = None
    lifecycle.canary_sender = None
    lifecycle.canary_activation_transport = None
    lifecycle.gate3d_runtime_rebind_task = None
    lifecycle._gate3d_runtime_rebind_event = asyncio.Event()
    lifecycle._gate3d_connection_callback_platforms = set()
    lifecycle._gate3d_runtime_generation = 0
    lifecycle._gate3d_failed_platform = None
    lifecycle._gate3d_rebind_state = ""
    monkeypatch.setattr(
        "astrbot.core.agent.canary_activation.resolve_gate3d_runtime_directory",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "gate3d",
    )
    transports: list[CanaryActivationFileTransport] = []

    def acl_failure_factory(service, path):
        transport = CanaryActivationFileTransport(
            service,
            path,
            runtime_dir=tmp_path / "runtime" / "gate3d",
            acl_setter=lambda _directory: False,
        )
        transports.append(transport)
        return transport

    lifecycle._create_gate3d_activation_transport = acl_failure_factory
    lifecycle._register_gate3d_connection_callbacks()
    lifecycle.gate3d_runtime_rebind_task = asyncio.create_task(
        lifecycle._watch_gate3d_runtime_rebind()
    )
    platform.bot._wsr_api_clients["connected"] = object()
    platform.bot.callbacks[0](object())
    for _ in range(20):
        if transports:
            break
        await asyncio.sleep(0.05)

    assert len(transports) == 1
    assert transports[0].start_failure_reason == "RUNTIME_DIRECTORY_ACL_FAILED"
    assert lifecycle.canary_runtime_path is None
    assert platform.calls == 0
    assert (
        "gate3d_file_transport_start=FAILED reason=RUNTIME_DIRECTORY_ACL_FAILED"
        in caplog.text
    )
    await lifecycle._close_gate3d_runtime_path()


@pytest.mark.asyncio
async def test_lifecycle_rebind_fails_closed_for_multiple_and_failed_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject ambiguous platforms and an errored worker without sending."""

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self, platform_id: str) -> None:
            self.calls = 0
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": platform_id})()
            self.bot = type(
                "Bot",
                (),
                {
                    "_wsr_api_clients": {"connected": object()},
                    "_wsr_event_clients": set(),
                },
            )()

        def meta(self):
            return self._meta

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    manager = PlatformManager.__new__(PlatformManager)
    first, second = Platform("one"), Platform("two")
    manager.platform_insts = [first, second]
    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    lifecycle.astrbot_config = {
        "platform_settings": {
            "enable_id_white_list": True,
            "id_whitelist": ["1238565"],
        }
    }
    lifecycle.platform_manager = manager
    lifecycle.canary_runtime_path = None
    lifecycle.canary_sender = None
    lifecycle.canary_activation_transport = None
    lifecycle.gate3d_runtime_rebind_task = None
    lifecycle._gate3d_runtime_generation = 0
    lifecycle._gate3d_failed_platform = None
    lifecycle._gate3d_rebind_state = ""
    monkeypatch.setattr(
        "astrbot.core.agent.canary_activation.resolve_gate3d_runtime_directory",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "gate3d",
    )
    lifecycle._create_gate3d_activation_transport = lambda service, path: (
        CanaryActivationFileTransport(
            service,
            path,
            runtime_dir=tmp_path / "runtime" / "gate3d",
            acl_setter=lambda _directory: True,
        )
    )

    assert await lifecycle._ensure_gate3d_runtime_ready() is False
    assert lifecycle.canary_runtime_path is None
    manager.platform_insts = [first]
    assert await lifecycle._ensure_gate3d_runtime_ready() is True
    transport = lifecycle.canary_activation_transport
    assert transport is not None
    transport.error = "RuntimeError"
    assert await lifecycle._ensure_gate3d_runtime_ready() is False
    assert lifecycle.canary_runtime_path is None
    assert first.calls == 0 and second.calls == 0
    await lifecycle._close_gate3d_runtime_path()


@pytest.mark.asyncio
async def test_lifecycle_file_transport_factory_is_local_and_narrow() -> None:
    """The production factory creates only the selected file transport."""

    lifecycle = AstrBotCoreLifecycle.__new__(AstrBotCoreLifecycle)
    transport = lifecycle._create_gate3d_activation_transport(object(), object())

    assert isinstance(transport, CanaryActivationFileTransport)


@pytest.mark.parametrize(
    "platforms",
    [
        [],
        [("webchat", PlatformStatus.RUNNING)],
        [("aiocqhttp", PlatformStatus.RUNNING)] * 2,
        [("aiocqhttp", PlatformStatus.STOPPED)],
    ],
)
def test_resolver_fails_closed_for_unusable_platform_sets(
    platforms: list[tuple[str, PlatformStatus]],
) -> None:
    """Resolution never sends and requires exactly one connected aiocqhttp platform."""

    class Platform:
        def __init__(self, name: str, status: PlatformStatus, index: int) -> None:
            self.status = status
            self.calls = 0
            self._meta = type("Meta", (), {"name": name, "id": f"platform-{index}"})()

        def meta(self):
            return self._meta

    manager = PlatformManager.__new__(PlatformManager)
    manager.platform_insts = [
        Platform(name, status, index) for index, (name, status) in enumerate(platforms)
    ]

    assert (
        manager.resolve_gate3d_frozen_canary_sender("1238565", "runtime", "config")
        is None
    )
    assert sum(item.calls for item in manager.platform_insts) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "drift",
    ["runtime", "config", "target", "removed", "replaced", "disconnected", "session"],
)
async def test_resolved_sender_fails_before_send_on_binding_drift(drift: str) -> None:
    """All runtime, config, ownership, and connection drift is fail-closed."""

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self, platform_id: str = "platform") -> None:
            self.calls = 0
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": platform_id})()
            self.bot = type(
                "Bot",
                (),
                {
                    "_wsr_api_clients": {"connected": object()},
                    "_wsr_event_clients": set(),
                },
            )()

        def meta(self):
            return self._meta

        async def send_by_session(self, _session, _message) -> None:
            self.calls += 1

    manager = PlatformManager.__new__(PlatformManager)
    platform = Platform()
    manager.platform_insts = [platform]
    values = {"runtime": "runtime", "config": "config", "target": "1238565"}
    sender = manager.resolve_gate3d_frozen_canary_sender(
        "1238565",
        "runtime",
        "config",
        target_supplier=lambda: values["target"],
        runtime_fingerprint_supplier=lambda: values["runtime"],
        config_fingerprint_supplier=lambda: values["config"],
    )
    assert sender is not None
    if drift == "runtime":
        values["runtime"] = "changed"
    elif drift == "config":
        values["config"] = "changed"
    elif drift == "target":
        values["target"] = "changed"
    elif drift == "removed":
        manager.platform_insts = []
    elif drift == "replaced":
        manager.platform_insts = [Platform("replacement")]
    elif drift == "session":
        platform._meta.id = "changed"
    else:
        platform.status = PlatformStatus.STOPPED

    with pytest.raises((RuntimeError, PermissionError)):
        await sender.send_once()
    assert platform.calls == 0


@pytest.mark.asyncio
async def test_fixed_timeout_maps_to_unknown_and_consumes_sender(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sender owns a non-overridable 15-second boundary with no retry."""

    class Platform:
        status = PlatformStatus.RUNNING

        def __init__(self) -> None:
            self.calls = 0
            self._meta = type("Meta", (), {"name": "aiocqhttp", "id": "platform"})()
            self.bot = type(
                "Bot",
                (),
                {
                    "_wsr_api_clients": {"connected": object()},
                    "_wsr_event_clients": set(),
                },
            )()

        def meta(self):
            return self._meta

        def send_by_session(self, _session, _message):
            self.calls += 1

            async def pending() -> None:
                await asyncio.sleep(3600)

            return pending()

    manager = PlatformManager.__new__(PlatformManager)
    platform = Platform()
    manager.platform_insts = [platform]
    source, config_fingerprint = "source", "config"
    runtime = runtime_fingerprint(source, config_fingerprint)
    state_path = tmp_path / "state.json"
    request = CanaryActivationRequest(
        "authorization",
        "nonce",
        datetime.now(UTC) + timedelta(minutes=1),
        "evidence",
        runtime,
        source,
        config_fingerprint,
    )
    CanaryActivationStateStore(state_path).initialize(request)
    sender = manager.resolve_gate3d_frozen_canary_sender(
        "1238565", runtime, config_fingerprint
    )
    assert sender is not None
    path = CanaryRuntimePath(
        {
            "platform_settings": {
                "enable_id_white_list": True,
                "id_whitelist": ["1238565"],
            }
        },
        manager,
        source_fingerprint=source,
        config_fingerprint=config_fingerprint,
        injected_sender=sender,
        state_path=state_path,
        transport_factory=_FakeFileTransport,
    )

    async def timeout(coroutine, *, timeout: int):
        assert timeout == 15
        coroutine.close()
        raise TimeoutError

    monkeypatch.setattr(
        "astrbot.core.platform.frozen_canary_sender.asyncio.wait_for", timeout
    )
    assert await path.start() is True
    receipt = await path.handle_one_shot_activation(request)

    assert receipt.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert platform.calls == 0
    assert CanaryActivationStateStore(state_path).snapshot()["budget_remaining"] == 1
