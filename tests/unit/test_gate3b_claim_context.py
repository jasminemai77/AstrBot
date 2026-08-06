"""Focused tests for immutable Gate 3B ClaimContext transport."""

from dataclasses import FrozenInstanceError, fields

import pytest

from astrbot.core.agent.claim_context import (
    CLAIM_CONTEXT_SCHEMA_VERSION,
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliveryCandidate,
    DeliverySurface,
    EvidenceReferenceSnapshot,
    ObserverStatus,
    RunIdentitySnapshot,
    validate_claim_context,
    validate_delivery_candidate,
)
from astrbot.core.agent.completion_check import CompletionCheckResult


def _identity(suffix: str = "1") -> RunIdentitySnapshot:
    return RunIdentitySnapshot(
        trace_id=f"trace-{suffix}",
        run_id=f"run-{suffix}",
        runtime_instance_id=f"runtime-{suffix}",
        event_binding_id=f"binding-{suffix}",
    )


def _decision() -> CompletionDecisionSnapshot:
    source = CompletionCheckResult(
        completion_status="PENDING_BACKGROUND",
        completion_reason="BACKGROUND_JOB_SUBMITTED",
        error_code="pending",
        valid_evidence_ids=("evidence-1",),
        required_actions_missing=("JOB_FINAL",),
        pending_job_ids=("job-1",),
    )
    return CompletionDecisionSnapshot(
        completion_status=source.completion_status,
        completion_reason=source.completion_reason,
        error_code=source.error_code,
        valid_evidence_ids=list(source.valid_evidence_ids),
        required_actions_missing=list(source.required_actions_missing),
        pending_job_ids=list(source.pending_job_ids),
    )


def _context(
    *,
    identity: RunIdentitySnapshot | None = None,
    binding: str = "binding-1",
    sequence: int = 1,
) -> ClaimContext:
    return ClaimContext(
        schema_version=CLAIM_CONTEXT_SCHEMA_VERSION,
        identity=identity or _identity(binding.removeprefix("binding-")),
        completion=_decision(),
        tool_required=True,
        input_modalities=["text", "image"],
        image_input_ids=["image-1"],
        created_sequence=sequence,
    )


def test_types_are_frozen_slotted_and_normalize_tuples() -> None:
    decision = _decision()
    context = _context()

    assert not hasattr(context, "__dict__")
    assert not hasattr(_identity(), "__dict__")
    assert not hasattr(decision, "__dict__")
    assert context.schema_version == 1
    assert context.input_modalities == ("text", "image")
    assert context.image_input_ids == ("image-1",)
    assert decision.valid_evidence_ids == ("evidence-1",)
    assert decision.required_actions_missing == ("JOB_FINAL",)
    assert decision.pending_job_ids == ("job-1",)
    with pytest.raises(FrozenInstanceError):
        context.created_sequence = 2  # type: ignore[misc]


def test_transport_schema_has_every_frozen_contract_field() -> None:
    assert {field.name for field in fields(RunIdentitySnapshot)} == {
        "trace_id",
        "run_id",
        "runtime_instance_id",
        "event_binding_id",
    }
    assert {field.name for field in fields(CompletionDecisionSnapshot)} == {
        "completion_status",
        "completion_reason",
        "error_code",
        "valid_evidence_ids",
        "required_actions_missing",
        "pending_job_ids",
    }
    assert {field.name for field in fields(ClaimContext)} == {
        "schema_version",
        "identity",
        "completion",
        "tool_required",
        "input_modalities",
        "image_input_ids",
        "created_sequence",
        "evidence_references",
    }
    assert {field.name for field in fields(DeliveryCandidate)} == {
        "candidate_id",
        "event_binding_id",
        "identity",
        "surface",
        "claim_types",
        "payload_digest",
        "segment_index",
        "segment_count",
        "created_sequence",
        "identity_complete",
        "identity_matches",
        "completion_published",
        "completion_phase",
        "observer_status",
        "related_job_id",
    }


def test_evidence_reference_is_frozen_slotted_and_typed() -> None:
    reference = EvidenceReferenceSnapshot(
        evidence_id="evidence-1",
        kind="tool_result",
        trace_id="trace-1",
        run_id="run-1",
        runtime_instance_id="runtime-1",
        input_id="input-1",
    )
    context = ClaimContext(
        schema_version=1,
        identity=_identity(),
        completion=_decision(),
        tool_required=True,
        input_modalities=(),
        image_input_ids=(),
        created_sequence=1,
        evidence_references=[reference],
    )

    assert not hasattr(reference, "__dict__")
    assert context.evidence_references == (reference,)
    with pytest.raises(FrozenInstanceError):
        reference.kind = "other"  # type: ignore[misc]
    with pytest.raises(TypeError, match="EvidenceReferenceSnapshot"):
        _context().__class__(
            schema_version=1,
            identity=_identity(),
            completion=_decision(),
            tool_required=True,
            input_modalities=(),
            image_input_ids=(),
            created_sequence=1,
            evidence_references=("not-a-reference",),  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "field_name",
    ["trace_id", "run_id", "runtime_instance_id", "event_binding_id"],
)
def test_identity_rejects_each_empty_segment(field_name: str) -> None:
    values = {
        "trace_id": "trace",
        "run_id": "run",
        "runtime_instance_id": "runtime",
        "event_binding_id": "binding",
    }
    values[field_name] = " "
    with pytest.raises(ValueError, match=field_name):
        RunIdentitySnapshot(**values)


@pytest.mark.parametrize(
    ("identity", "binding", "sequence", "expected"),
    [
        (_identity("other"), "binding-1", 1, ObserverStatus.IDENTITY_MISMATCH),
        (_identity(), "binding-other", 1, ObserverStatus.EVENT_BINDING_MISMATCH),
        (_identity(), "binding-1", 2, ObserverStatus.CREATED_SEQUENCE_MISMATCH),
    ],
)
def test_validation_rejects_identity_binding_and_generation_mismatch(
    identity: RunIdentitySnapshot,
    binding: str,
    sequence: int,
    expected: ObserverStatus,
) -> None:
    assert (
        validate_claim_context(
            _context(),
            identity=identity,
            event_binding_id=binding,
            created_sequence=sequence,
        )
        is expected
    )


def test_cross_event_and_old_same_event_generation_are_rejected() -> None:
    context = _context(sequence=1)
    assert (
        validate_claim_context(
            context,
            identity=_identity(),
            event_binding_id="event-b",
            created_sequence=1,
        )
        is ObserverStatus.EVENT_BINDING_MISMATCH
    )
    assert (
        validate_claim_context(
            context,
            identity=_identity(),
            event_binding_id="binding-1",
            created_sequence=2,
        )
        is ObserverStatus.CREATED_SEQUENCE_MISMATCH
    )


def test_completion_result_fields_are_copied_without_loss() -> None:
    decision = _decision()
    assert {
        field.name: getattr(decision, field.name) for field in fields(decision)
    } == {
        "completion_status": "PENDING_BACKGROUND",
        "completion_reason": "BACKGROUND_JOB_SUBMITTED",
        "error_code": "pending",
        "valid_evidence_ids": ("evidence-1",),
        "required_actions_missing": ("JOB_FINAL",),
        "pending_job_ids": ("job-1",),
    }


def test_transport_types_contain_no_mutable_or_runtime_objects() -> None:
    context = _context()
    candidate_fields = {field.name for field in fields(DeliveryCandidate)}

    assert all(
        not isinstance(getattr(context.completion, field.name), (list, dict))
        for field in fields(context.completion)
    )
    assert {"event", "runner", "store", "message_chain", "payload"}.isdisjoint(
        candidate_fields
    )
    assert DeliverySurface.TERMINAL_RESPONSE.value == "TERMINAL_RESPONSE"


def test_delivery_candidate_contract_and_three_way_validation() -> None:
    identity = _identity()
    context = _context()
    candidate = DeliveryCandidate(
        candidate_id="candidate-1",
        event_binding_id=identity.event_binding_id,
        identity=identity,
        surface=DeliverySurface.TERMINAL_RESPONSE,
        claim_types=[ClaimType.SAFE_NON_EXECUTIONAL],
        payload_digest="digest",
        segment_index=0,
        segment_count=1,
        created_sequence=1,
        identity_complete=True,
        identity_matches=True,
        completion_published=True,
        completion_phase="post_completion",
        observer_status=ObserverStatus.MATCHED,
    )

    assert candidate.claim_types == (ClaimType.SAFE_NON_EXECUTIONAL,)
    assert candidate.segment_index == 0
    assert candidate.segment_count == 1
    assert not hasattr(candidate, "__dict__")
    assert (
        validate_delivery_candidate(
            candidate,
            context,
            identity=identity,
            event_binding_id=identity.event_binding_id,
            created_sequence=1,
        )
        is ObserverStatus.MATCHED
    )
