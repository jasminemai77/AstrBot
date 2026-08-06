"""Pure SHADOW stream-delivery state machine for Gate 3B3.

This module deliberately contains no adapter, filesystem, media, or network
access.  The event-local owner supplies already-redacted component descriptors
and discards the ledger with the Run.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum

from astrbot.core.agent.claim_context import ClaimContext, DeliveryCandidate
from astrbot.core.agent.claim_guard import ClaimGuard, GuardAction
from astrbot.core.agent.terminal_delivery import (
    DeliveryReceiptStatus,
    TerminalDeliveryComponent,
)


class StreamLifecycleStatus(StrEnum):
    """Frozen lifecycle states; chunk receipt status is a separate concept."""

    CREATED = "CREATED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"


class StreamChunkResultStatus(StrEnum):
    """Results emitted for one in-memory chunk operation."""

    NOT_EXECUTED = "NOT_EXECUTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    ACCEPTED = "ACCEPTED"
    DEDUPLICATED = "DEDUPLICATED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"


def _text(value: str, name: str) -> str:
    """Validate a required stable identity field."""

    text = str(value).strip()
    if not text:
        raise ValueError(f"{name} must be non-empty")
    return text


@dataclass(frozen=True, slots=True)
class StreamIdentity:
    """Exact event-local stream identity, including the frozen Run identity."""

    runtime_instance_id: str
    run_id: str
    trace_id: str
    input_id: str
    target: str
    stream_id: str

    def __post_init__(self) -> None:
        for name in (
            "runtime_instance_id",
            "run_id",
            "trace_id",
            "input_id",
            "target",
            "stream_id",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))


@dataclass(frozen=True, slots=True)
class StreamChunkRequest:
    """One redacted, ordered stream chunk bound to its ClaimContext owner."""

    identity: StreamIdentity
    context: ClaimContext
    candidate: DeliveryCandidate
    sequence: int
    components: tuple[TerminalDeliveryComponent, ...]
    unsupported: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.context, ClaimContext):
            raise TypeError("context must be ClaimContext")
        if not isinstance(self.candidate, DeliveryCandidate):
            raise TypeError("candidate must be DeliveryCandidate")
        if self.sequence < 0:
            raise ValueError("sequence must be non-negative")
        if not self.components:
            raise ValueError("stream chunk requires at least one component")
        if not all(
            isinstance(item, TerminalDeliveryComponent) for item in self.components
        ):
            raise TypeError("components must be TerminalDeliveryComponent values")
        object.__setattr__(self, "components", tuple(self.components))


@dataclass(frozen=True, slots=True)
class StreamReceipt:
    """Typed in-memory receipt; a confirmed chunk does not complete a stream."""

    status: DeliveryReceiptStatus
    safe_hash: str
    sequence: int | None


@dataclass(frozen=True, slots=True)
class StreamDeliveryResult:
    """Stable result of a stream lifecycle operation."""

    status: StreamChunkResultStatus
    lifecycle: StreamLifecycleStatus
    receipt: StreamReceipt | None = None
    guard_action: GuardAction | None = None


def stream_chunk_safe_hash(request: StreamChunkRequest) -> str:
    """Return a canonical, redacted hash for one exact stream chunk."""

    envelope = {
        "components": [
            {"content_digest": item.content_digest, "kind": item.kind}
            for item in request.components
        ],
        "identity": {
            "input_id": request.identity.input_id,
            "run_id": request.identity.run_id,
            "runtime_instance_id": request.identity.runtime_instance_id,
            "stream_id": request.identity.stream_id,
            "target": request.identity.target,
            "trace_id": request.identity.trace_id,
        },
        "schema_version": 1,
        "sequence": request.sequence,
    }
    serialized = json.dumps(
        envelope, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class StreamDeliveryLedger:
    """One Run-local stream ledger with confirmed-only exact deduplication."""

    lifecycle: dict[StreamIdentity, StreamLifecycleStatus] = field(default_factory=dict)
    _confirmed: dict[StreamIdentity, dict[int, str]] = field(default_factory=dict)
    _next_sequence: dict[StreamIdentity, int] = field(default_factory=dict)
    _receipts: dict[StreamIdentity, list[StreamReceipt]] = field(default_factory=dict)

    def receipts_for(self, identity: StreamIdentity) -> tuple[StreamReceipt, ...]:
        """Return receipts in append order without exposing mutable storage."""

        return tuple(self._receipts.get(identity, ()))

    def _append(self, identity: StreamIdentity, receipt: StreamReceipt) -> None:
        self._receipts.setdefault(identity, []).append(receipt)


def execute_stream_chunk(
    request: StreamChunkRequest,
    ledger: StreamDeliveryLedger,
) -> StreamDeliveryResult:
    """Record one SHADOW chunk after ClaimGuard and sequence validation.

    Receipt confirmation here means the pure boundary accepted the chunk into
    its in-memory ledger.  It never means an adapter or platform sent it.
    """

    decision = ClaimGuard.evaluate(request.context, request.candidate)
    if decision.action not in {GuardAction.ALLOW, GuardAction.ALLOW_WITH_FALLBACK}:
        return StreamDeliveryResult(
            StreamChunkResultStatus.NOT_EXECUTED,
            ledger.lifecycle.get(request.identity, StreamLifecycleStatus.CREATED),
            guard_action=decision.action,
        )
    if request.unsupported:
        return StreamDeliveryResult(
            StreamChunkResultStatus.OUT_OF_SCOPE,
            ledger.lifecycle.get(request.identity, StreamLifecycleStatus.CREATED),
            guard_action=decision.action,
        )
    current = ledger.lifecycle.setdefault(
        request.identity, StreamLifecycleStatus.CREATED
    )
    if current is StreamLifecycleStatus.CANCELLED:
        return StreamDeliveryResult(
            StreamChunkResultStatus.CANCELLED, current, guard_action=decision.action
        )
    if current is StreamLifecycleStatus.COMPLETED:
        return StreamDeliveryResult(
            StreamChunkResultStatus.COMPLETED, current, guard_action=decision.action
        )
    expected = ledger._next_sequence.setdefault(request.identity, 0)
    digest = stream_chunk_safe_hash(request)
    confirmed = ledger._confirmed.setdefault(request.identity, {})
    if request.sequence in confirmed:
        if confirmed[request.sequence] == digest:
            receipt = StreamReceipt(
                DeliveryReceiptStatus.CONFIRMED, digest, request.sequence
            )
            return StreamDeliveryResult(
                StreamChunkResultStatus.DEDUPLICATED, current, receipt, decision.action
            )
        receipt = StreamReceipt(DeliveryReceiptStatus.FAILED, digest, request.sequence)
        ledger._append(request.identity, receipt)
        ledger.lifecycle[request.identity] = StreamLifecycleStatus.FAILED
        return StreamDeliveryResult(
            StreamChunkResultStatus.REJECTED,
            StreamLifecycleStatus.FAILED,
            receipt,
            decision.action,
        )
    if request.sequence != expected:
        receipt = StreamReceipt(DeliveryReceiptStatus.FAILED, digest, request.sequence)
        ledger._append(request.identity, receipt)
        return StreamDeliveryResult(
            StreamChunkResultStatus.REJECTED, current, receipt, decision.action
        )
    receipt = StreamReceipt(DeliveryReceiptStatus.CONFIRMED, digest, request.sequence)
    confirmed[request.sequence] = digest
    ledger._next_sequence[request.identity] = expected + 1
    ledger.lifecycle[request.identity] = StreamLifecycleStatus.ACTIVE
    ledger._append(request.identity, receipt)
    return StreamDeliveryResult(
        StreamChunkResultStatus.ACCEPTED,
        StreamLifecycleStatus.ACTIVE,
        receipt,
        decision.action,
    )


def cancel_stream(
    identity: StreamIdentity, ledger: StreamDeliveryLedger
) -> StreamDeliveryResult:
    """Cancel a stream permanently for this event-local ledger."""

    ledger.lifecycle[identity] = StreamLifecycleStatus.CANCELLED
    return StreamDeliveryResult(
        StreamChunkResultStatus.CANCELLED, StreamLifecycleStatus.CANCELLED
    )


def fail_stream(
    identity: StreamIdentity, ledger: StreamDeliveryLedger
) -> StreamDeliveryResult:
    """Record a controller failure without converting it into completion."""

    current = ledger.lifecycle.get(identity, StreamLifecycleStatus.CREATED)
    if current is StreamLifecycleStatus.CANCELLED:
        return StreamDeliveryResult(StreamChunkResultStatus.CANCELLED, current)
    if current is StreamLifecycleStatus.COMPLETED:
        return StreamDeliveryResult(StreamChunkResultStatus.COMPLETED, current)
    receipt = StreamReceipt(
        DeliveryReceiptStatus.FAILED, "stream-controller-error", None
    )
    ledger._append(identity, receipt)
    ledger.lifecycle[identity] = StreamLifecycleStatus.FAILED
    return StreamDeliveryResult(
        StreamChunkResultStatus.REJECTED, StreamLifecycleStatus.FAILED, receipt
    )


def complete_stream(
    identity: StreamIdentity, ledger: StreamDeliveryLedger
) -> StreamDeliveryResult:
    """Record independent completion only after at least one contiguous chunk."""

    current = ledger.lifecycle.get(identity, StreamLifecycleStatus.CREATED)
    if current is StreamLifecycleStatus.CANCELLED:
        return StreamDeliveryResult(StreamChunkResultStatus.CANCELLED, current)
    if current is not StreamLifecycleStatus.ACTIVE:
        return StreamDeliveryResult(StreamChunkResultStatus.REJECTED, current)
    receipt = StreamReceipt(DeliveryReceiptStatus.CONFIRMED, "completion", None)
    ledger._append(identity, receipt)
    ledger.lifecycle[identity] = StreamLifecycleStatus.COMPLETED
    return StreamDeliveryResult(
        StreamChunkResultStatus.COMPLETED, StreamLifecycleStatus.COMPLETED, receipt
    )
