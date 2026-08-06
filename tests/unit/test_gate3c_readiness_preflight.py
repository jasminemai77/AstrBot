"""Gate 3C focused tests for the pure SHADOW readiness/preflight boundary."""

from __future__ import annotations

import pytest

from astrbot.core.agent.readiness_preflight import (
    AdapterCapability,
    DeliveryRoute,
    FailureBudget,
    ReadinessBlockReason,
    ReadinessLedger,
    ReadinessPolicy,
    ReadinessRequest,
    ReadinessVerdict,
    evaluate_readiness,
)
from astrbot.core.agent.stream_delivery import StreamLifecycleStatus
from astrbot.core.agent.terminal_delivery import DeliveryReceiptStatus


def _policy(**changes: object) -> ReadinessPolicy:
    """Return a passing SHADOW/NO_GO policy with caller overrides."""

    values: dict[str, object] = {
        "adapter_allowlist": frozenset({"fake-adapter"}),
        "target_allowlist": frozenset({"target-a"}),
        "expected_runtime_fingerprint": "runtime-v1",
        "expected_config_fingerprint": "config-v1",
        "kill_switch_engaged": False,
    }
    values.update(changes)
    return ReadinessPolicy(**values)


def _request(**changes: object) -> ReadinessRequest:
    """Return a no-I/O passing readiness request with caller overrides."""

    values: dict[str, object] = {
        "run_id": "run-a",
        "input_id": "input-a",
        "adapter_id": "fake-adapter",
        "target": "target-a",
        "route": DeliveryRoute.TERMINAL,
        "runtime_fingerprint": "runtime-v1",
        "config_fingerprint": "config-v1",
        "capability": AdapterCapability(
            "fake-adapter", frozenset({DeliveryRoute.TERMINAL})
        ),
    }
    values.update(changes)
    return ReadinessRequest(**values)


@pytest.mark.parametrize(
    (
        "case",
        "request_changes",
        "policy_changes",
        "budget",
        "expected_verdict",
        "expected_reason",
    ),
    [
        (
            "AR-01-default-kill",
            {},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.KILL_SWITCH_ENGAGED,
        ),
        (
            "AR-02-shadow-only",
            {},
            {"workflow_mode": "LIVE"},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.SHADOW_ONLY,
        ),
        (
            "AR-03-no-go",
            {},
            {"deployment": "GO"},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DEPLOYMENT_NO_GO,
        ),
        (
            "AR-04-capability",
            {"capability": None},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.CAPABILITY_MISSING,
        ),
        (
            "AR-05-route",
            {"route": DeliveryRoute.STREAM},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.ROUTE_NOT_SUPPORTED,
        ),
        (
            "AR-06-adapter-list",
            {
                "adapter_id": "other",
                "capability": AdapterCapability(
                    "other", frozenset({DeliveryRoute.TERMINAL})
                ),
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.ADAPTER_NOT_ALLOWLISTED,
        ),
        (
            "AR-07-target-list",
            {"target": "other"},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.TARGET_NOT_ALLOWLISTED,
        ),
        (
            "AR-08-runtime",
            {"runtime_fingerprint": "other"},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.RUNTIME_FINGERPRINT_MISMATCH,
        ),
        (
            "AR-09-config",
            {"config_fingerprint": "other"},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.CONFIG_FINGERPRINT_MISMATCH,
        ),
        (
            "AR-10-budget",
            {},
            {},
            FailureBudget(1, 1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.FAILURE_BUDGET_EXHAUSTED,
        ),
        (
            "AR-11-unknown-receipt",
            {"receipt_status": DeliveryReceiptStatus.UNKNOWN},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_UNKNOWN,
        ),
        (
            "AR-12-unknown-lifecycle",
            {"lifecycle_status": StreamLifecycleStatus.UNKNOWN},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_UNKNOWN,
        ),
        (
            "AR-13-partial-receipt",
            {"receipt_status": DeliveryReceiptStatus.PARTIAL},
            {},
            FailureBudget(1),
            ReadinessVerdict.DEGRADED,
            ReadinessBlockReason.DELIVERY_PARTIAL,
        ),
        (
            "AR-14-partial-lifecycle",
            {"lifecycle_status": StreamLifecycleStatus.PARTIAL},
            {},
            FailureBudget(1),
            ReadinessVerdict.DEGRADED,
            ReadinessBlockReason.DELIVERY_PARTIAL,
        ),
        (
            "AR-15-failed-receipt",
            {"receipt_status": DeliveryReceiptStatus.FAILED},
            {},
            FailureBudget(2),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_FAILED,
        ),
        (
            "AR-16-failed-lifecycle",
            {"lifecycle_status": StreamLifecycleStatus.FAILED},
            {},
            FailureBudget(2),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_FAILED,
        ),
        (
            "AR-17-gate-3d",
            {"activation_requested": True},
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.GATE_3D_NOT_AUTHORIZED,
        ),
        (
            "AR-18-terminal-ready",
            {},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-19-stream-capable",
            {
                "route": DeliveryRoute.STREAM,
                "capability": AdapterCapability(
                    "fake-adapter", frozenset({DeliveryRoute.STREAM})
                ),
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-20-vision-capable",
            {
                "route": DeliveryRoute.VISION,
                "capability": AdapterCapability(
                    "fake-adapter", frozenset({DeliveryRoute.VISION})
                ),
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-21-direct-capable",
            {
                "route": DeliveryRoute.DIRECT_SEND,
                "capability": AdapterCapability(
                    "fake-adapter", frozenset({DeliveryRoute.DIRECT_SEND})
                ),
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-22-clear-confirmed",
            {"receipt_status": DeliveryReceiptStatus.CONFIRMED},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-23-clear-completed",
            {"lifecycle_status": StreamLifecycleStatus.COMPLETED},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-24-attempted-is-clear",
            {"receipt_status": DeliveryReceiptStatus.SEND_ATTEMPTED},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-25-capability-unknown-map",
            {
                "capability": AdapterCapability(
                    "fake-adapter",
                    frozenset({DeliveryRoute.TERMINAL}),
                    frozenset({DeliveryReceiptStatus.CONFIRMED}),
                ),
                "receipt_status": DeliveryReceiptStatus.UNKNOWN,
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_UNKNOWN,
        ),
        (
            "AR-26-capability-unknown-life",
            {
                "capability": AdapterCapability(
                    "fake-adapter",
                    frozenset({DeliveryRoute.TERMINAL}),
                    lifecycle_statuses=frozenset({StreamLifecycleStatus.ACTIVE}),
                ),
                "lifecycle_status": StreamLifecycleStatus.UNKNOWN,
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_UNKNOWN,
        ),
        (
            "AR-27-capability-id-mismatch",
            {
                "capability": AdapterCapability(
                    "different", frozenset({DeliveryRoute.TERMINAL})
                )
            },
            {},
            FailureBudget(1),
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.CAPABILITY_MISSING,
        ),
        (
            "AR-28-fingerprint-deterministic",
            {},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-29-audit-safe",
            {},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
        (
            "AR-30-no-real-send",
            {},
            {},
            FailureBudget(1),
            ReadinessVerdict.READY,
            ReadinessBlockReason.NONE,
        ),
    ],
)
def test_gate3c_active_reproduction_matrix(
    case: str,
    request_changes: dict[str, object],
    policy_changes: dict[str, object],
    budget: FailureBudget,
    expected_verdict: ReadinessVerdict,
    expected_reason: ReadinessBlockReason,
) -> None:
    """Validate each frozen AR case through the pure local boundary."""

    policy = _policy(**policy_changes)
    if case == "AR-01-default-kill":
        policy = ReadinessPolicy()
    result = evaluate_readiness(
        _request(**request_changes), policy, budget, ReadinessLedger()
    )

    assert result.verdict is expected_verdict
    assert result.reason is expected_reason
    assert result.real_send_authorized is False
    if case == "AR-29-audit-safe":
        assert "target-a" not in repr(result.audit)
    if case == "AR-28-fingerprint-deterministic":
        assert (
            result.audit.request_hash
            == evaluate_readiness(
                _request(), _policy(), FailureBudget(1), ReadinessLedger()
            ).audit.request_hash
        )


def test_duplicate_preflight_is_idempotently_blocked() -> None:
    """Ensure an identical Run/input/route candidate cannot bypass preflight."""

    ledger = ReadinessLedger()
    assert (
        evaluate_readiness(_request(), _policy(), FailureBudget(2), ledger).verdict
        is ReadinessVerdict.READY
    )
    duplicate = evaluate_readiness(_request(), _policy(), FailureBudget(2), ledger)
    assert duplicate.reason is ReadinessBlockReason.DUPLICATE_PREFLIGHT


def test_failed_result_consumes_the_local_budget() -> None:
    """Ensure failed delivery never becomes confirmation and exhausts budget."""

    budget = FailureBudget(1)
    failed = evaluate_readiness(
        _request(receipt_status=DeliveryReceiptStatus.FAILED),
        _policy(),
        budget,
        ReadinessLedger(),
    )
    after = evaluate_readiness(
        _request(input_id="next"), _policy(), budget, ReadinessLedger()
    )
    assert failed.reason is ReadinessBlockReason.DELIVERY_FAILED
    assert after.reason is ReadinessBlockReason.FAILURE_BUDGET_EXHAUSTED


def test_request_is_immutable_and_audit_is_redacted() -> None:
    """Ensure callers retain their request and audit exposes only safe values."""

    request = _request(target="sensitive-target")
    policy = _policy(target_allowlist=frozenset({"sensitive-target"}))
    result = evaluate_readiness(request, policy, FailureBudget(1), ReadinessLedger())
    assert request.target == "sensitive-target"
    assert "sensitive-target" not in repr(result.audit)
    with pytest.raises(AttributeError):
        request.target = "other"  # type: ignore[misc]
