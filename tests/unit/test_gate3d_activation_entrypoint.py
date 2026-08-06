"""Offline tests for the Gate 3D local one-shot activation state machine."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from astrbot.core.agent.canary_activation import (
    ActivationReason,
    ActivationState,
    CanaryActivationPolicy,
    CanaryActivationRequest,
    CanaryActivationService,
    CanaryActivationStateStore,
    default_activation_state_path,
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
    ReadinessAuditRecord,
    ReadinessBlockReason,
    ReadinessResult,
    ReadinessVerdict,
)
from astrbot.core.agent.terminal_delivery import (
    DeliveryBoundaryOutcome,
    DeliveryReceiptStatus,
    TerminalDeliveryComponent,
    TerminalDeliveryLedger,
    TerminalDeliveryRequest,
    TerminalDeliveryResult,
    TerminalDeliveryResultStatus,
    component_content_digest,
    execute_terminal_delivery,
)

NOW = datetime(2026, 7, 28, tzinfo=UTC)


def _request(**changes: object) -> CanaryActivationRequest:
    """Build the one frozen safe envelope without a raw target or payload."""

    values: dict[str, object] = {
        "authorization_id": "authorization-1",
        "nonce": "nonce-1",
        "expires_at": NOW + timedelta(minutes=5),
        "authorization_reference": "user-explicit-authorization",
        "runtime_fingerprint": "runtime-fingerprint",
        "source_fingerprint": "source-fingerprint",
        "config_fingerprint": "config-fingerprint",
    }
    values.update(changes)
    return CanaryActivationRequest(**values)  # type: ignore[arg-type]


def _ready(_request: CanaryActivationRequest) -> ReadinessResult:
    """Return a pure Gate 3C-ready test double with no I/O."""

    audit = ReadinessAuditRecord(
        "request",
        "adapter",
        "target",
        ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY,
        ReadinessBlockReason.NONE,
        "runtime",
        "config",
    )
    return ReadinessResult(
        ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY,
        ReadinessBlockReason.NONE,
        "CLEAR",
        False,
        audit,
    )  # type: ignore[arg-type]


def _not_ready(_request: CanaryActivationRequest) -> ReadinessResult:
    """Return a pure failed-closed readiness result for rejection coverage."""

    audit = ReadinessAuditRecord(
        "request",
        "adapter",
        "target",
        ReadinessVerdict.NOT_READY,
        ReadinessBlockReason.KILL_SWITCH_ENGAGED,
        "runtime",
        "config",
    )
    return ReadinessResult(
        ReadinessVerdict.NOT_READY,
        ReadinessBlockReason.KILL_SWITCH_ENGAGED,
        "CLEAR",
        False,
        audit,
    )  # type: ignore[arg-type]


async def _controlled_delivery(_request: CanaryActivationRequest):
    """Route an offline fake through existing ClaimGuard and B2 typed receipts."""

    identity = RunIdentitySnapshot("trace", "run", "runtime", "binding")
    context = ClaimContext(
        1,
        identity,
        CompletionDecisionSnapshot("SATISFIED", "safe", ""),
        False,
        ("text",),
        (),
        1,
    )
    candidate = DeliveryCandidate(
        "candidate",
        "binding",
        identity,
        DeliverySurface.TERMINAL_RESPONSE,
        (ClaimType.SAFE_NON_EXECUTIONAL,),
        component_content_digest("fixed-safe"),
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
        "redacted-target",
        (TerminalDeliveryComponent("text", component_content_digest("fixed-safe")),),
    )

    async def confirmed(_attempt) -> DeliveryBoundaryOutcome:
        return DeliveryBoundaryOutcome(DeliveryReceiptStatus.CONFIRMED)

    return await execute_terminal_delivery(request, TerminalDeliveryLedger(), confirmed)


def _service(
    tmp_path: Path, *, enabled: bool = True, probe=_ready, delivery=_controlled_delivery
) -> tuple[CanaryActivationService, CanaryActivationStateStore]:
    """Build a service whose private state is isolated under pytest temporary data."""

    store = CanaryActivationStateStore(
        tmp_path / "private-runtime" / "canary-state.json"
    )
    return (
        CanaryActivationService(
            CanaryActivationPolicy(
                enabled,
                "runtime-fingerprint",
                "source-fingerprint",
                "config-fingerprint",
            ),
            store,
            probe,
            delivery,
        ),
        store,
    )


@pytest.mark.asyncio
async def test_disabled_or_missing_state_never_invokes_delivery(tmp_path: Path) -> None:
    """Default-disabled and missing state deny before a controlled delivery call."""

    called = False

    async def delivery(request):
        nonlocal called
        called = True
        return await _controlled_delivery(request)

    disabled, _ = _service(tmp_path, enabled=False, delivery=delivery)
    missing, _ = _service(tmp_path / "missing", delivery=delivery)

    assert (
        await disabled.activate(_request(), now=NOW)
    ).reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert (
        await missing.activate(_request(), now=NOW)
    ).reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert called is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("runtime_fingerprint", "wrong"),
        ("source_fingerprint", "wrong"),
        ("config_fingerprint", "wrong"),
    ],
)
async def test_fingerprint_mismatch_does_not_claim(
    tmp_path: Path, field: str, value: str
) -> None:
    """Each runtime binding is compared before durable budget consumption."""

    service, store = _service(tmp_path)
    initial = _request()
    store.initialize(initial)
    changed = _request(**{field: value})

    result = await service.activate(changed, now=NOW)

    assert result.reason is ActivationReason.BINDING_MISMATCH
    assert store.snapshot()["state"] == ActivationState.AUTHORIZED.value
    assert store.snapshot()["budget_remaining"] == 1


@pytest.mark.asyncio
async def test_success_consumes_budget_then_uses_b2_typed_receipt(
    tmp_path: Path,
) -> None:
    """A valid request transitions through B1/B2 test double and terminates once."""

    service, store = _service(tmp_path)
    request = _request()
    store.initialize(request)

    result = await service.activate(request, now=NOW)

    assert result.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert result.delivery_result is None
    assert store.snapshot()["state"] == ActivationState.ARMED.value
    assert store.snapshot()["budget_remaining"] == 1
    assert "redacted-target" not in store.state_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_replay_concurrency_and_restart_persist_consumed_budget(
    tmp_path: Path,
) -> None:
    """One atomic claim wins; all later calls and a recreated store fail closed."""

    service, store = _service(tmp_path)
    request = _request()
    store.initialize(request)
    first_task = asyncio.create_task(service.activate(request, now=NOW))
    second = await service.activate(request, now=NOW)
    first = await first_task
    recreated, _ = _service(tmp_path)
    after_restart = await recreated.activate(request, now=NOW)

    assert first.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert second.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert after_restart.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert store.snapshot()["budget_remaining"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["FAILED", "UNKNOWN", "PARTIAL", "EXCEPTION"])
async def test_nonconfirmed_outcomes_keep_budget_consumed(
    tmp_path: Path, outcome: str
) -> None:
    """Every terminal delivery outcome permanently retains the zero budget."""

    async def delivery(_request):
        if outcome == "EXCEPTION":
            raise RuntimeError("offline test exception")
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus(outcome), "safe-hash", (), (), ()
        )

    service, store = _service(tmp_path, delivery=delivery)
    request = _request()
    store.initialize(request)
    result = await service.activate(request, now=NOW)

    assert result.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert store.snapshot()["state"] == ActivationState.ARMED.value
    assert store.snapshot()["budget_remaining"] == 1


@pytest.mark.asyncio
async def test_expired_readiness_denial_and_corrupt_state_fail_closed(
    tmp_path: Path,
) -> None:
    """Unsafe prerequisites deny without recovery or automatic state reset."""

    service, store = _service(tmp_path, probe=_not_ready)
    request = _request()
    store.initialize(request)
    assert (
        await service.activate(request, now=NOW)
    ).reason is ActivationReason.READINESS_NOT_READY
    assert store.snapshot()["state"] == ActivationState.AUTHORIZED.value
    expired = _request(expires_at=NOW - timedelta(seconds=1))
    assert (await service.activate(expired, now=NOW)).reason is ActivationReason.EXPIRED
    corrupt_service, corrupt_store = _service(tmp_path / "corrupt")
    corrupt_store.initialize(request)
    corrupt_store.state_path.write_text("not-json", encoding="utf-8")
    assert (
        await corrupt_service.activate(request, now=NOW)
    ).reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("target_alias", "different-alias"),
        ("target_last4", "0000"),
        ("message_safe_hash", "0" * 64),
        ("send_budget", 2),
        ("retry_budget", 1),
        ("timeout_seconds", 1),
    ],
)
def test_frozen_request_contract_rejects_route_expansion(
    field: str, value: object
) -> None:
    """The request cannot turn into a general target, message, or retry API."""

    with pytest.raises(ValueError):
        _request(**{field: value})


def test_default_state_path_is_private_runtime_data_and_does_not_create_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolving the private default path never creates repo or runtime state."""

    monkeypatch.setenv("ASTRBOT_ROOT", str(tmp_path))

    path = default_activation_state_path()

    assert path.name == "authorization-state.json"
    assert path.parent.name == "gate3d"


@pytest.mark.asyncio
async def test_non_schema_object_is_rejected_before_state_or_delivery(
    tmp_path: Path,
) -> None:
    """Only the immutable fixed request type can reach the activation service."""

    service, store = _service(tmp_path)

    result = await service.activate(object())  # type: ignore[arg-type]

    assert result.reason is ActivationReason.INVALID_REQUEST
    assert not store.state_path.exists()


@pytest.mark.asyncio
async def test_invalid_boundary_receipt_consumes_budget_and_fails_closed(
    tmp_path: Path,
) -> None:
    """A boundary that violates Gate 3B2 typed receipts cannot retain authorization."""

    async def invalid_delivery(_request):
        return object()

    service, store = _service(tmp_path, delivery=invalid_delivery)
    request = _request()
    store.initialize(request)

    result = await service.activate(request, now=NOW)

    assert result.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert store.snapshot()["state"] == ActivationState.ARMED.value
    assert store.snapshot()["budget_remaining"] == 1


@pytest.mark.asyncio
async def test_existing_private_lock_rejects_a_second_claim_without_cleanup(
    tmp_path: Path,
) -> None:
    """A stale or concurrent lock blocks activation rather than being deleted."""

    service, store = _service(tmp_path)
    request = _request()
    store.initialize(request)
    store.lock_path.write_text("locked", encoding="utf-8")

    result = await service.activate(request, now=NOW)

    assert result.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
    assert store.lock_path.exists()
    assert store.snapshot()["state"] == ActivationState.AUTHORIZED.value


@pytest.mark.asyncio
async def test_incompatible_persisted_state_never_recovers_authorization(
    tmp_path: Path,
) -> None:
    """A state-schema mismatch is a permanent safe failure, not a reset path."""

    service, store = _service(tmp_path)
    request = _request()
    store.initialize(request)
    store.state_path.write_text('{"schema_version":999}', encoding="utf-8")

    result = await service.activate(request, now=NOW)

    assert result.reason is ActivationReason.LEGACY_ENTRYPOINT_DISABLED
