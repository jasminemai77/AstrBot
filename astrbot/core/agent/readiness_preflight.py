"""Pure Gate 3C SHADOW readiness and controlled-canary preflight.

This module deliberately has no event, adapter, filesystem, database, or
network dependency.  It decides whether a future, separately-authorized Gate
3D canary would meet its local safety prerequisites; it never authorizes or
performs delivery.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from astrbot.core.agent.canary_runtime_path import CanaryActivationContext
from astrbot.core.agent.stream_delivery import StreamLifecycleStatus
from astrbot.core.agent.terminal_delivery import DeliveryReceiptStatus


class DeliveryRoute(StrEnum):
    """The delivery surface that a capability explicitly declares."""

    TERMINAL = "TERMINAL"
    STREAM = "STREAM"
    VISION = "VISION"
    DIRECT_SEND = "DIRECT_SEND"


class ReadinessVerdict(StrEnum):
    """Closed local preflight verdicts."""

    READY = "READY"
    NOT_READY = "NOT_READY"
    DEGRADED = "DEGRADED"
    READY_FOR_ONE_SHOT_CANARY = "READY_FOR_ONE_SHOT_CANARY"


class ReadinessBlockReason(StrEnum):
    """Stable, non-sensitive reasons for a failed-closed decision."""

    NONE = "NONE"
    SHADOW_ONLY = "SHADOW_ONLY"
    DEPLOYMENT_NO_GO = "DEPLOYMENT_NO_GO"
    KILL_SWITCH_ENGAGED = "KILL_SWITCH_ENGAGED"
    GATE_3D_NOT_AUTHORIZED = "GATE_3D_NOT_AUTHORIZED"
    CAPABILITY_MISSING = "CAPABILITY_MISSING"
    ROUTE_NOT_SUPPORTED = "ROUTE_NOT_SUPPORTED"
    ADAPTER_NOT_ALLOWLISTED = "ADAPTER_NOT_ALLOWLISTED"
    TARGET_NOT_ALLOWLISTED = "TARGET_NOT_ALLOWLISTED"
    RUNTIME_FINGERPRINT_MISMATCH = "RUNTIME_FINGERPRINT_MISMATCH"
    CONFIG_FINGERPRINT_MISMATCH = "CONFIG_FINGERPRINT_MISMATCH"
    FAILURE_BUDGET_EXHAUSTED = "FAILURE_BUDGET_EXHAUSTED"
    DELIVERY_UNKNOWN = "DELIVERY_UNKNOWN"
    DELIVERY_PARTIAL = "DELIVERY_PARTIAL"
    DELIVERY_FAILED = "DELIVERY_FAILED"
    DUPLICATE_PREFLIGHT = "DUPLICATE_PREFLIGHT"


class DeliveryState(StrEnum):
    """Safe mapping of existing Gate 3B2/3B3 receipt and lifecycle states."""

    CLEAR = "CLEAR"
    UNKNOWN = "UNKNOWN"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


def _required(value: str, field_name: str) -> str:
    """Normalize a required immutable identity field.

    Args:
        value: Candidate field value.
        field_name: Stable label used in a validation error.

    Returns:
        A stripped non-empty string.

    Raises:
        ValueError: If the field is empty after normalization.
    """

    normalized = str(value).strip()
    if not normalized:
        raise ValueError(f"{field_name} must be non-empty")
    return normalized


@dataclass(frozen=True, slots=True)
class AdapterCapability:
    """Explicit local declaration for one adapter without invoking it."""

    adapter_id: str
    routes: frozenset[DeliveryRoute]
    receipt_statuses: frozenset[DeliveryReceiptStatus] = frozenset(
        DeliveryReceiptStatus
    )
    lifecycle_statuses: frozenset[StreamLifecycleStatus] = frozenset(
        StreamLifecycleStatus
    )

    def __post_init__(self) -> None:
        """Validate the declared adapter-only capability contract."""

        object.__setattr__(self, "adapter_id", _required(self.adapter_id, "adapter_id"))
        object.__setattr__(self, "routes", frozenset(self.routes))
        object.__setattr__(self, "receipt_statuses", frozenset(self.receipt_statuses))
        object.__setattr__(
            self, "lifecycle_statuses", frozenset(self.lifecycle_statuses)
        )
        if not self.routes:
            raise ValueError("routes must not be empty")


@dataclass(frozen=True, slots=True)
class ReadinessPolicy:
    """Frozen local policy; defaults intentionally prevent readiness."""

    adapter_allowlist: frozenset[str] = frozenset()
    target_allowlist: frozenset[str] = frozenset()
    expected_runtime_fingerprint: str = ""
    expected_config_fingerprint: str = ""
    workflow_mode: str = "SHADOW"
    deployment: str = "DEPLOYMENT_NO_GO"
    kill_switch_engaged: bool = True

    def __post_init__(self) -> None:
        """Freeze normalized allowlist and fingerprint values."""

        object.__setattr__(
            self,
            "adapter_allowlist",
            frozenset(
                _required(item, "adapter allowlist item")
                for item in self.adapter_allowlist
            ),
        )
        object.__setattr__(
            self,
            "target_allowlist",
            frozenset(
                _required(item, "target allowlist item")
                for item in self.target_allowlist
            ),
        )
        object.__setattr__(
            self,
            "expected_runtime_fingerprint",
            _required(self.expected_runtime_fingerprint, "expected_runtime_fingerprint")
            if self.expected_runtime_fingerprint
            else "",
        )
        object.__setattr__(
            self,
            "expected_config_fingerprint",
            _required(self.expected_config_fingerprint, "expected_config_fingerprint")
            if self.expected_config_fingerprint
            else "",
        )


@dataclass(frozen=True, slots=True)
class ReadinessRequest:
    """Immutable redacted preflight input; it contains no outbound payload."""

    run_id: str
    input_id: str
    adapter_id: str
    target: str
    route: DeliveryRoute
    runtime_fingerprint: str
    config_fingerprint: str
    capability: AdapterCapability | None = None
    receipt_status: DeliveryReceiptStatus | None = None
    lifecycle_status: StreamLifecycleStatus | None = None
    activation_requested: bool = False
    canary_context: CanaryActivationContext | None = None

    def __post_init__(self) -> None:
        """Validate identity and preserve the caller's immutable input."""

        for field_name in (
            "run_id",
            "input_id",
            "adapter_id",
            "target",
            "runtime_fingerprint",
            "config_fingerprint",
        ):
            object.__setattr__(
                self, field_name, _required(getattr(self, field_name), field_name)
            )
        if not isinstance(self.route, DeliveryRoute):
            raise TypeError("route must be DeliveryRoute")
        if self.capability is not None and not isinstance(
            self.capability, AdapterCapability
        ):
            raise TypeError("capability must be AdapterCapability or None")
        if self.canary_context is not None and not isinstance(
            self.canary_context, CanaryActivationContext
        ):
            raise TypeError("canary_context must be CanaryActivationContext or None")


@dataclass(frozen=True, slots=True)
class ReadinessAuditRecord:
    """Redacted local audit record with no target, payload, credential, or token."""

    request_hash: str
    adapter_hash: str
    target_hash: str
    verdict: ReadinessVerdict
    reason: ReadinessBlockReason
    runtime_fingerprint: str
    config_fingerprint: str


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    """Typed preflight result that never grants real-send authority."""

    verdict: ReadinessVerdict
    reason: ReadinessBlockReason
    delivery_state: DeliveryState
    real_send_authorized: bool
    audit: ReadinessAuditRecord


@dataclass(slots=True)
class FailureBudget:
    """Request-local failed-delivery budget; no persistence is used."""

    maximum: int
    consumed: int = 0

    def __post_init__(self) -> None:
        """Validate the bounded non-negative budget."""

        if self.maximum < 0 or self.consumed < 0:
            raise ValueError("failure budget values must be non-negative")

    @property
    def exhausted(self) -> bool:
        """Return whether a later canary candidate must be blocked."""

        return self.consumed >= self.maximum

    def consume_failed_delivery(self) -> None:
        """Record one failed delivery outcome in this in-memory budget."""

        self.consumed += 1


@dataclass(slots=True)
class ReadinessLedger:
    """Run-local idempotency and redacted audit ledger."""

    _seen: set[str] = field(default_factory=set)
    _audit: list[ReadinessAuditRecord] = field(default_factory=list)

    def audit_records(self) -> tuple[ReadinessAuditRecord, ...]:
        """Return immutable audit snapshots in append order."""

        return tuple(self._audit)


def _digest(value: str) -> str:
    """Return a privacy-safe hash for a local identifier.

    Args:
        value: Local source identifier that must not be retained in audit output.

    Returns:
        A lowercase SHA-256 hexadecimal digest.
    """

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def readiness_request_hash(request: ReadinessRequest) -> str:
    """Build the deterministic, redacted idempotency identity.

    Args:
        request: Immutable local preflight request.

    Returns:
        Canonical SHA-256 request identity without raw target in the audit record.
    """

    envelope = {
        "adapter": request.adapter_id,
        "config_fingerprint": request.config_fingerprint,
        "input_id": request.input_id,
        "route": request.route.value,
        "run_id": request.run_id,
        "runtime_fingerprint": request.runtime_fingerprint,
        "target": request.target,
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
    return _digest(encoded)


def map_delivery_state(
    capability: AdapterCapability,
    receipt_status: DeliveryReceiptStatus | None,
    lifecycle_status: StreamLifecycleStatus | None,
) -> DeliveryState:
    """Map existing Gate 3B2/3B3 state without redefining either model.

    Args:
        capability: Adapter's explicit supported status declaration.
        receipt_status: Existing terminal receipt, when one is available.
        lifecycle_status: Existing stream lifecycle state, when one is available.

    Returns:
        A conservative local delivery condition.
    """

    if receipt_status is not None and receipt_status not in capability.receipt_statuses:
        return DeliveryState.UNKNOWN
    if (
        lifecycle_status is not None
        and lifecycle_status not in capability.lifecycle_statuses
    ):
        return DeliveryState.UNKNOWN
    if (
        receipt_status is DeliveryReceiptStatus.FAILED
        or lifecycle_status is StreamLifecycleStatus.FAILED
    ):
        return DeliveryState.FAILED
    if (
        receipt_status is DeliveryReceiptStatus.PARTIAL
        or lifecycle_status is StreamLifecycleStatus.PARTIAL
    ):
        return DeliveryState.PARTIAL
    if (
        receipt_status is DeliveryReceiptStatus.UNKNOWN
        or lifecycle_status is StreamLifecycleStatus.UNKNOWN
    ):
        return DeliveryState.UNKNOWN
    return DeliveryState.CLEAR


def _result(
    request: ReadinessRequest,
    ledger: ReadinessLedger,
    verdict: ReadinessVerdict,
    reason: ReadinessBlockReason,
    delivery_state: DeliveryState,
) -> ReadinessResult:
    """Create and retain one redacted result without exposing caller data."""

    request_hash = readiness_request_hash(request)
    audit = ReadinessAuditRecord(
        request_hash=request_hash,
        adapter_hash=_digest(request.adapter_id),
        target_hash=_digest(request.target),
        verdict=verdict,
        reason=reason,
        runtime_fingerprint=request.runtime_fingerprint,
        config_fingerprint=request.config_fingerprint,
    )
    ledger._audit.append(audit)
    return ReadinessResult(verdict, reason, delivery_state, False, audit)


def evaluate_readiness(
    request: ReadinessRequest,
    policy: ReadinessPolicy,
    budget: FailureBudget,
    ledger: ReadinessLedger,
) -> ReadinessResult:
    """Evaluate pure SHADOW safety prerequisites without outbound side effects.

    Args:
        request: Immutable candidate and optional existing delivery state.
        policy: Frozen local allowlists, fingerprints, and kill switch.
        budget: Run-local failed-delivery budget.
        ledger: Run-local idempotency and safe audit record holder.

    Returns:
        A fail-closed result whose ``real_send_authorized`` is always false.
    """

    request_hash = readiness_request_hash(request)
    capability = request.capability
    delivery_state = (
        map_delivery_state(capability, request.receipt_status, request.lifecycle_status)
        if capability is not None
        else DeliveryState.UNKNOWN
    )
    if policy.kill_switch_engaged:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.KILL_SWITCH_ENGAGED,
            delivery_state,
        )
    if policy.workflow_mode != "SHADOW":
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.SHADOW_ONLY,
            delivery_state,
        )
    if policy.deployment != "DEPLOYMENT_NO_GO":
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DEPLOYMENT_NO_GO,
            delivery_state,
        )
    if request.activation_requested and request.canary_context is None:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.GATE_3D_NOT_AUTHORIZED,
            delivery_state,
        )
    if capability is None or capability.adapter_id != request.adapter_id:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.CAPABILITY_MISSING,
            delivery_state,
        )
    if request.route not in capability.routes:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.ROUTE_NOT_SUPPORTED,
            delivery_state,
        )
    if request.adapter_id not in policy.adapter_allowlist:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.ADAPTER_NOT_ALLOWLISTED,
            delivery_state,
        )
    if request.target not in policy.target_allowlist:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.TARGET_NOT_ALLOWLISTED,
            delivery_state,
        )
    if request.runtime_fingerprint != policy.expected_runtime_fingerprint:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.RUNTIME_FINGERPRINT_MISMATCH,
            delivery_state,
        )
    if request.config_fingerprint != policy.expected_config_fingerprint:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.CONFIG_FINGERPRINT_MISMATCH,
            delivery_state,
        )
    if budget.exhausted:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.FAILURE_BUDGET_EXHAUSTED,
            delivery_state,
        )
    if delivery_state is DeliveryState.UNKNOWN:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_UNKNOWN,
            delivery_state,
        )
    if delivery_state is DeliveryState.PARTIAL:
        return _result(
            request,
            ledger,
            ReadinessVerdict.DEGRADED,
            ReadinessBlockReason.DELIVERY_PARTIAL,
            delivery_state,
        )
    if delivery_state is DeliveryState.FAILED:
        budget.consume_failed_delivery()
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DELIVERY_FAILED,
            delivery_state,
        )
    if request_hash in ledger._seen:
        return _result(
            request,
            ledger,
            ReadinessVerdict.NOT_READY,
            ReadinessBlockReason.DUPLICATE_PREFLIGHT,
            delivery_state,
        )
    ledger._seen.add(request_hash)
    if request.activation_requested:
        context = request.canary_context
        if context is None or not context.is_current(
            now=datetime.now(UTC),
            runtime=request.runtime_fingerprint,
            config=request.config_fingerprint,
            target=request.target,
        ):
            return _result(
                request,
                ledger,
                ReadinessVerdict.NOT_READY,
                ReadinessBlockReason.GATE_3D_NOT_AUTHORIZED,
                delivery_state,
            )
        return _result(
            request,
            ledger,
            ReadinessVerdict.READY_FOR_ONE_SHOT_CANARY,
            ReadinessBlockReason.NONE,
            delivery_state,
        )
    return _result(
        request,
        ledger,
        ReadinessVerdict.READY,
        ReadinessBlockReason.NONE,
        delivery_state,
    )
