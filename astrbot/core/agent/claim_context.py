"""Immutable Gate 3B shadow-delivery context types."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from typing import Any

CLAIM_CONTEXT_TRANSPORT_KEY = "agent_claim_context_v1"
CLAIM_CONTEXT_SCHEMA_VERSION = 1


class DeliverySurface(StrEnum):
    """Stable Agent delivery surface identifiers."""

    TERMINAL_RESPONSE = "TERMINAL_RESPONSE"
    DIRECT_TOOL_DELIVERY = "DIRECT_TOOL_DELIVERY"
    STREAMING_DELTA = "STREAMING_DELTA"
    PROGRESS_TELEMETRY = "PROGRESS_TELEMETRY"
    BACKGROUND_NOTIFICATION = "BACKGROUND_NOTIFICATION"
    ERROR_FALLBACK = "ERROR_FALLBACK"
    LIVE_TTS_OUTPUT = "LIVE_TTS_OUTPUT"
    UNCLASSIFIED_AGENT_DELIVERY = "UNCLASSIFIED_AGENT_DELIVERY"


class ClaimType(StrEnum):
    """Stable producer-declared claim categories for shadow observation."""

    TOOL_EXECUTED = "TOOL_EXECUTED"
    TOOL_RESULT_OBTAINED = "TOOL_RESULT_OBTAINED"
    SEARCH_COMPLETED = "SEARCH_COMPLETED"
    IMAGE_ANALYZED = "IMAGE_ANALYZED"
    MESSAGE_SENT = "MESSAGE_SENT"
    BACKGROUND_SUBMITTED = "BACKGROUND_SUBMITTED"
    BACKGROUND_COMPLETED = "BACKGROUND_COMPLETED"
    USER_GOAL_SATISFIED = "USER_GOAL_SATISFIED"
    PARTIAL_RESULT = "PARTIAL_RESULT"
    FAILURE_OR_UNAVAILABLE = "FAILURE_OR_UNAVAILABLE"
    UNKNOWN_HIGH_RISK_CLAIM = "UNKNOWN_HIGH_RISK_CLAIM"
    SAFE_NON_EXECUTIONAL = "SAFE_NON_EXECUTIONAL"
    PROGRESS_ONLY = "PROGRESS_ONLY"


class ObserverStatus(StrEnum):
    """Stable validation outcomes emitted by the shadow observer."""

    MATCHED = "MATCHED"
    CONTEXT_MISSING = "CONTEXT_MISSING"
    IDENTITY_INCOMPLETE = "IDENTITY_INCOMPLETE"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    EVENT_BINDING_MISMATCH = "EVENT_BINDING_MISMATCH"
    CREATED_SEQUENCE_MISMATCH = "CREATED_SEQUENCE_MISMATCH"
    CANDIDATE_DUPLICATE = "CANDIDATE_DUPLICATE"


def _required_text(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} must be non-empty")
    return text


@dataclass(frozen=True, slots=True)
class RunIdentitySnapshot:
    """Immutable identity for exactly one Agent Run."""

    trace_id: str
    run_id: str
    runtime_instance_id: str
    event_binding_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "trace_id", _required_text(self.trace_id, "trace_id"))
        object.__setattr__(self, "run_id", _required_text(self.run_id, "run_id"))
        object.__setattr__(
            self,
            "runtime_instance_id",
            _required_text(self.runtime_instance_id, "runtime_instance_id"),
        )
        object.__setattr__(
            self,
            "event_binding_id",
            _required_text(self.event_binding_id, "event_binding_id"),
        )


@dataclass(frozen=True, slots=True)
class CompletionDecisionSnapshot:
    """Immutable copy of a complete CompletionCheckResult."""

    completion_status: str
    completion_reason: str
    error_code: str
    valid_evidence_ids: tuple[str, ...] = ()
    required_actions_missing: tuple[str, ...] = ()
    pending_job_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "completion_status", str(self.completion_status))
        object.__setattr__(self, "completion_reason", str(self.completion_reason))
        object.__setattr__(self, "error_code", str(self.error_code))
        object.__setattr__(
            self, "valid_evidence_ids", tuple(map(str, self.valid_evidence_ids))
        )
        object.__setattr__(
            self,
            "required_actions_missing",
            tuple(map(str, self.required_actions_missing)),
        )
        object.__setattr__(
            self, "pending_job_ids", tuple(map(str, self.pending_job_ids))
        )


@dataclass(frozen=True, slots=True)
class EvidenceReferenceSnapshot:
    """Immutable identity-only reference to upstream-validated Evidence."""

    evidence_id: str
    kind: str
    trace_id: str
    run_id: str
    runtime_instance_id: str
    input_id: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "evidence_id", _required_text(self.evidence_id, "evidence_id")
        )
        object.__setattr__(self, "kind", _required_text(self.kind, "kind"))
        object.__setattr__(self, "trace_id", _required_text(self.trace_id, "trace_id"))
        object.__setattr__(self, "run_id", _required_text(self.run_id, "run_id"))
        object.__setattr__(
            self,
            "runtime_instance_id",
            _required_text(self.runtime_instance_id, "runtime_instance_id"),
        )
        object.__setattr__(self, "input_id", str(self.input_id or "").strip())


@dataclass(frozen=True, slots=True)
class ClaimContext:
    """Immutable completion context transported on one event binding."""

    schema_version: int
    identity: RunIdentitySnapshot
    completion: CompletionDecisionSnapshot | None
    tool_required: bool
    input_modalities: tuple[str, ...]
    image_input_ids: tuple[str, ...]
    created_sequence: int
    evidence_references: tuple[EvidenceReferenceSnapshot, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version < 1
        ):
            raise ValueError("schema_version must be a positive integer")
        if not isinstance(self.identity, RunIdentitySnapshot):
            raise TypeError("identity must be RunIdentitySnapshot")
        if self.completion is not None and not isinstance(
            self.completion, CompletionDecisionSnapshot
        ):
            raise TypeError("completion must be CompletionDecisionSnapshot or None")
        object.__setattr__(self, "tool_required", bool(self.tool_required))
        object.__setattr__(
            self, "input_modalities", tuple(map(str, self.input_modalities))
        )
        object.__setattr__(
            self, "image_input_ids", tuple(map(str, self.image_input_ids))
        )
        if not all(
            isinstance(reference, EvidenceReferenceSnapshot)
            for reference in self.evidence_references
        ):
            raise TypeError(
                "evidence_references must contain EvidenceReferenceSnapshot values"
            )
        object.__setattr__(self, "evidence_references", tuple(self.evidence_references))
        if (
            isinstance(self.created_sequence, bool)
            or not isinstance(self.created_sequence, int)
            or self.created_sequence < 1
        ):
            raise ValueError("created_sequence must be a positive integer")


@dataclass(frozen=True, slots=True)
class DeliveryCandidate:
    """Immutable privacy-safe record for one observed delivery candidate."""

    candidate_id: str
    event_binding_id: str
    identity: RunIdentitySnapshot
    surface: DeliverySurface
    claim_types: tuple[ClaimType, ...]
    payload_digest: str
    segment_index: int | None
    segment_count: int | None
    created_sequence: int
    identity_complete: bool
    identity_matches: bool
    completion_published: bool
    completion_phase: str
    observer_status: ObserverStatus
    related_job_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "candidate_id", _required_text(self.candidate_id, "candidate_id")
        )
        object.__setattr__(
            self,
            "event_binding_id",
            _required_text(self.event_binding_id, "event_binding_id"),
        )
        if not isinstance(self.identity, RunIdentitySnapshot):
            raise TypeError("identity must be RunIdentitySnapshot")
        object.__setattr__(
            self, "claim_types", tuple(ClaimType(value) for value in self.claim_types)
        )
        object.__setattr__(self, "payload_digest", str(self.payload_digest))
        object.__setattr__(self, "completion_phase", str(self.completion_phase))
        if self.related_job_id is not None:
            object.__setattr__(
                self,
                "related_job_id",
                _required_text(self.related_job_id, "related_job_id"),
            )

    @property
    def claim_type(self) -> ClaimType:
        """Return the first claim type for compatibility with S0 readers."""

        return self.claim_types[0]


def validate_claim_context(
    context: ClaimContext | None,
    *,
    identity: RunIdentitySnapshot | None,
    event_binding_id: str,
    created_sequence: int,
) -> ObserverStatus:
    """Validate that a context belongs to the active event-local Run binding.

    Args:
        context: Published immutable context, if completion has occurred.
        identity: Active immutable Run identity.
        event_binding_id: Active event-local binding ID.
        created_sequence: Active event-local generation.

    Returns:
        A stable observer validation status.
    """

    if context is None:
        return ObserverStatus.CONTEXT_MISSING
    if identity is None:
        return ObserverStatus.IDENTITY_INCOMPLETE
    if context.identity != identity:
        return ObserverStatus.IDENTITY_MISMATCH
    if (
        context.identity.event_binding_id != event_binding_id
        or event_binding_id != identity.event_binding_id
    ):
        return ObserverStatus.EVENT_BINDING_MISMATCH
    if context.created_sequence != created_sequence:
        return ObserverStatus.CREATED_SEQUENCE_MISMATCH
    return ObserverStatus.MATCHED


def validate_delivery_candidate(
    candidate: DeliveryCandidate,
    context: ClaimContext | None,
    *,
    identity: RunIdentitySnapshot | None,
    event_binding_id: str,
    created_sequence: int,
) -> ObserverStatus:
    """Validate candidate, context, and current event binding together.

    Args:
        candidate: Immutable candidate being appended.
        context: Current event-local ClaimContext, when published.
        identity: Current event-local Run identity.
        event_binding_id: Current event-local binding ID.
        created_sequence: Current event-local generation.

    Returns:
        A stable observer validation status.
    """

    status = validate_claim_context(
        context,
        identity=identity,
        event_binding_id=event_binding_id,
        created_sequence=created_sequence,
    )
    if identity is None:
        return ObserverStatus.IDENTITY_INCOMPLETE
    if candidate.identity != identity or (
        context is not None and candidate.identity != context.identity
    ):
        return ObserverStatus.IDENTITY_MISMATCH
    if (
        candidate.event_binding_id != identity.event_binding_id
        or candidate.event_binding_id != event_binding_id
    ):
        return ObserverStatus.EVENT_BINDING_MISMATCH
    if candidate.created_sequence != created_sequence:
        return ObserverStatus.CREATED_SEQUENCE_MISMATCH
    return status


def payload_digest(payload: Any) -> str:
    """Return a diagnostic-only digest without retaining the payload.

    This low-trust shadow diagnostic is not a canonical send hash and must not
    be used for dedupe, receipt, or completion truth.

    Args:
        payload: Candidate payload used only while calculating the digest.

    Returns:
        A hexadecimal SHA-256 diagnostic digest.
    """

    try:
        digest_input = str(payload)
    except Exception:
        digest_input = f"<unavailable:{type(payload).__name__}>"
    return sha256(digest_input.encode("utf-8", errors="replace")).hexdigest()
