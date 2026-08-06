"""Pure SHADOW terminal-delivery state machine for Gate 3B2."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum

from astrbot.core.agent.canary_runtime_path import CanaryActivationContext
from astrbot.core.agent.claim_context import ClaimContext, DeliveryCandidate
from astrbot.core.agent.claim_guard import ClaimGuard, GuardAction


class DeliveryReceiptStatus(StrEnum):
    """Closed receipt statuses frozen by Gate 3B2."""

    SEND_ATTEMPTED = "SEND_ATTEMPTED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


class TerminalDeliveryResultStatus(StrEnum):
    """Structured result states for the SHADOW delivery boundary."""

    NOT_EXECUTED = "NOT_EXECUTED"
    NOT_EXECUTED_OUT_OF_SCOPE = "NOT_EXECUTED_OUT_OF_SCOPE"
    DEDUPLICATED = "DEDUPLICATED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


def _normalized(value: str) -> str:
    """Return one NFC-normalized required string.

    Args:
        value: Source text that is part of the frozen delivery envelope.

    Returns:
        A non-empty NFC-normalized string.

    Raises:
        ValueError: If the normalized source text is empty.
    """

    normalized = unicodedata.normalize("NFC", str(value)).strip()
    if not normalized:
        raise ValueError("terminal delivery fields must be non-empty")
    return normalized


def component_content_digest(value: object) -> str:
    """Return a privacy-safe digest of normalized component content.

    Args:
        value: Transient component content used only while hashing.

    Returns:
        A lowercase SHA-256 digest without retaining the source content.
    """

    text = unicodedata.normalize("NFC", str(value))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class TerminalDeliveryComponent:
    """One ordered, privacy-safe terminal component descriptor."""

    kind: str
    content_digest: str

    def __post_init__(self) -> None:
        """Normalize immutable component fields."""

        object.__setattr__(self, "kind", _normalized(self.kind))
        digest = str(self.content_digest).lower()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("content_digest must be a SHA-256 hex digest")
        object.__setattr__(self, "content_digest", digest)


@dataclass(frozen=True, slots=True)
class TerminalDeliveryRequest:
    """Immutable pre-send request with no raw terminal payload."""

    candidate: DeliveryCandidate
    context: ClaimContext
    input_id: str
    target: str
    components: tuple[TerminalDeliveryComponent, ...]
    unsupported: bool = False
    canary_context: CanaryActivationContext | None = None

    def __post_init__(self) -> None:
        """Validate and normalize the frozen request boundary."""

        if not isinstance(self.candidate, DeliveryCandidate):
            raise TypeError("candidate must be DeliveryCandidate")
        if not isinstance(self.context, ClaimContext):
            raise TypeError("context must be ClaimContext")
        object.__setattr__(self, "input_id", _normalized(self.input_id))
        object.__setattr__(self, "target", _normalized(self.target))
        if not self.components:
            raise ValueError("terminal delivery requires at least one component")
        if not all(
            isinstance(component, TerminalDeliveryComponent)
            for component in self.components
        ):
            raise TypeError("components must contain TerminalDeliveryComponent values")
        object.__setattr__(self, "components", tuple(self.components))
        if self.canary_context is not None and not isinstance(
            self.canary_context, CanaryActivationContext
        ):
            raise TypeError("canary_context must be CanaryActivationContext or None")


@dataclass(frozen=True, slots=True)
class DeliveryKey:
    """Exact same-Run dedupe identity."""

    runtime_instance_id: str
    run_id: str
    trace_id: str
    input_id: str
    target: str
    safe_hash: str


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    """Privacy-safe receipt retained only in the request-local ledger."""

    status: DeliveryReceiptStatus
    safe_hash: str
    attempted_component_indexes: tuple[int, ...]
    confirmed_component_indexes: tuple[int, ...] = ()
    error_kind: str = ""


@dataclass(frozen=True, slots=True)
class DeliveryBoundaryOutcome:
    """Fake-adapter result accepted by the SHADOW boundary."""

    status: DeliveryReceiptStatus
    confirmed_component_indexes: tuple[int, ...] = ()
    platform_message_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TerminalDeliveryAttempt:
    """Immutable, redacted adapter input for one controlled attempt."""

    request: TerminalDeliveryRequest
    component_indexes: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class TerminalDeliveryResult:
    """Immutable outcome of one terminal-delivery state-machine invocation."""

    status: TerminalDeliveryResultStatus
    safe_hash: str
    receipts: tuple[DeliveryReceipt, ...]
    attempted_component_indexes: tuple[int, ...]
    confirmed_component_indexes: tuple[int, ...]
    guard_action: GuardAction | None = None


ShadowAdapter = Callable[[TerminalDeliveryAttempt], Awaitable[DeliveryBoundaryOutcome]]


def terminal_delivery_safe_hash(request: TerminalDeliveryRequest) -> str:
    """Calculate the frozen canonical SHA-256 terminal-delivery hash.

    Args:
        request: Immutable request containing only redacted component digests.

    Returns:
        The hexadecimal SHA-256 of canonical UTF-8 JSON.
    """

    identity = request.candidate.identity
    envelope = {
        "components": [
            {"content_digest": component.content_digest, "kind": component.kind}
            for component in request.components
        ],
        "input_id": request.input_id,
        "run_identity": {
            "run_id": identity.run_id,
            "runtime_instance_id": identity.runtime_instance_id,
            "trace_id": identity.trace_id,
        },
        "schema_version": 1,
        "target": request.target,
    }
    serialized = json.dumps(
        envelope,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def terminal_delivery_key(request: TerminalDeliveryRequest) -> DeliveryKey:
    """Build the exact same-Run dedupe key.

    Args:
        request: Immutable request to identify.

    Returns:
        A key containing the frozen Run, target, input, and hash boundaries.
    """

    identity = request.candidate.identity
    return DeliveryKey(
        runtime_instance_id=identity.runtime_instance_id,
        run_id=identity.run_id,
        trace_id=identity.trace_id,
        input_id=request.input_id,
        target=request.target,
        safe_hash=terminal_delivery_safe_hash(request),
    )


@dataclass(slots=True)
class TerminalDeliveryLedger:
    """In-memory, Run-local receipt ledger with confirmed-only dedupe."""

    _receipts: dict[DeliveryKey, list[DeliveryReceipt]] = field(default_factory=dict)
    _confirmed_indexes: dict[DeliveryKey, set[int]] = field(default_factory=dict)
    _final_confirmed: set[DeliveryKey] = field(default_factory=set)

    def receipts_for(self, key: DeliveryKey) -> tuple[DeliveryReceipt, ...]:
        """Return a stable snapshot of receipts for one exact key.

        Args:
            key: Exact request identity.

        Returns:
            Receipts in append order.
        """

        return tuple(self._receipts.get(key, ()))

    def _append(self, key: DeliveryKey, receipt: DeliveryReceipt) -> None:
        self._receipts.setdefault(key, []).append(receipt)


async def execute_terminal_delivery(
    request: TerminalDeliveryRequest,
    ledger: TerminalDeliveryLedger,
    adapter: ShadowAdapter | None = None,
    canary_sender: ShadowAdapter | None = None,
) -> TerminalDeliveryResult:
    """Execute one pure SHADOW delivery attempt without real outbound I/O.

    Args:
        request: Immutable candidate, context, and safe-envelope input.
        ledger: In-memory ledger owned by one Run/event only.
        adapter: Optional fake adapter used exclusively by isolated validation.

    Returns:
        A typed result containing attempted and final receipt records.
    """

    key = terminal_delivery_key(request)
    safe_hash = key.safe_hash
    if request.unsupported:
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.NOT_EXECUTED_OUT_OF_SCOPE,
            safe_hash,
            (),
            (),
            (),
        )

    if canary_sender is not None and request.canary_context is None:
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.NOT_EXECUTED_OUT_OF_SCOPE,
            safe_hash,
            (),
            (),
            (),
        )

    decision = ClaimGuard.evaluate(request.context, request.candidate)
    if decision.action not in {GuardAction.ALLOW, GuardAction.ALLOW_WITH_FALLBACK}:
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.NOT_EXECUTED,
            safe_hash,
            (),
            (),
            (),
            decision.action,
        )

    if key in ledger._final_confirmed:
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.DEDUPLICATED,
            safe_hash,
            ledger.receipts_for(key),
            (),
            tuple(sorted(ledger._confirmed_indexes.get(key, set()))),
            decision.action,
        )

    all_indexes = tuple(range(len(request.components)))
    prior_confirmed = ledger._confirmed_indexes.get(key, set())
    attempted_indexes = tuple(
        index for index in all_indexes if index not in prior_confirmed
    )
    attempted = DeliveryReceipt(
        DeliveryReceiptStatus.SEND_ATTEMPTED,
        safe_hash,
        attempted_indexes,
    )
    ledger._append(key, attempted)

    selected_sender = canary_sender if request.canary_context is not None else adapter
    if selected_sender is None:
        final = DeliveryReceipt(
            DeliveryReceiptStatus.UNKNOWN, safe_hash, attempted_indexes
        )
        ledger._append(key, final)
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.UNKNOWN,
            safe_hash,
            (attempted, final),
            attempted_indexes,
            tuple(sorted(prior_confirmed)),
            decision.action,
        )

    try:
        outcome = await selected_sender(
            TerminalDeliveryAttempt(request, attempted_indexes)
        )
    except Exception as exc:
        final = DeliveryReceipt(
            DeliveryReceiptStatus.FAILED,
            safe_hash,
            attempted_indexes,
            error_kind=type(exc).__name__,
        )
        ledger._append(key, final)
        return TerminalDeliveryResult(
            TerminalDeliveryResultStatus.FAILED,
            safe_hash,
            (attempted, final),
            attempted_indexes,
            tuple(sorted(prior_confirmed)),
            decision.action,
        )

    if not isinstance(outcome, DeliveryBoundaryOutcome):
        outcome = DeliveryBoundaryOutcome(DeliveryReceiptStatus.UNKNOWN)
    confirmed_indexes = set(outcome.confirmed_component_indexes)
    if not confirmed_indexes.issubset(set(attempted_indexes)):
        outcome = DeliveryBoundaryOutcome(DeliveryReceiptStatus.UNKNOWN)
        confirmed_indexes = set()
    if outcome.status is DeliveryReceiptStatus.CONFIRMED:
        confirmed_indexes = set(attempted_indexes)
    combined_confirmed = prior_confirmed | confirmed_indexes
    if outcome.status is DeliveryReceiptStatus.CONFIRMED and combined_confirmed == set(
        all_indexes
    ):
        final_status = DeliveryReceiptStatus.CONFIRMED
        result_status = TerminalDeliveryResultStatus.CONFIRMED
        ledger._final_confirmed.add(key)
    elif outcome.status is DeliveryReceiptStatus.PARTIAL or confirmed_indexes:
        final_status = DeliveryReceiptStatus.PARTIAL
        result_status = TerminalDeliveryResultStatus.PARTIAL
        ledger._confirmed_indexes[key] = combined_confirmed
    elif outcome.status is DeliveryReceiptStatus.FAILED:
        final_status = DeliveryReceiptStatus.FAILED
        result_status = TerminalDeliveryResultStatus.FAILED
    else:
        final_status = DeliveryReceiptStatus.UNKNOWN
        result_status = TerminalDeliveryResultStatus.UNKNOWN
    final = DeliveryReceipt(
        final_status,
        safe_hash,
        attempted_indexes,
        tuple(sorted(combined_confirmed)),
    )
    ledger._append(key, final)
    return TerminalDeliveryResult(
        result_status,
        safe_hash,
        (attempted, final),
        attempted_indexes,
        tuple(sorted(combined_confirmed)),
        decision.action,
    )
