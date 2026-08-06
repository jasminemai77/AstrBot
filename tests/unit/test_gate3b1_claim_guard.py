"""Focused Gate 3B1 ClaimGuard contract tests."""

from dataclasses import FrozenInstanceError
from itertools import permutations

import pytest

from astrbot.core.agent.claim_context import (
    ClaimContext,
    ClaimType,
    CompletionDecisionSnapshot,
    DeliveryCandidate,
    DeliverySurface,
    EvidenceReferenceSnapshot,
    ObserverStatus,
    RunIdentitySnapshot,
)
from astrbot.core.agent.claim_guard import (
    ClaimGuard,
    ClaimGuardDecision,
    ContextMatchStatus,
    GuardAction,
    GuardReasonCode,
    NextCheck,
)


def _identity(suffix: str = "1") -> RunIdentitySnapshot:
    return RunIdentitySnapshot(
        trace_id=f"trace-{suffix}",
        run_id=f"run-{suffix}",
        runtime_instance_id=f"runtime-{suffix}",
        event_binding_id=f"binding-{suffix}",
    )


def _reference(
    kind: str,
    *,
    suffix: str = "1",
    input_id: str = "NOT_APPLICABLE",
    evidence_id: str = "evidence-1",
) -> EvidenceReferenceSnapshot:
    return EvidenceReferenceSnapshot(
        evidence_id=evidence_id,
        kind=kind,
        trace_id=f"trace-{suffix}",
        run_id=f"run-{suffix}",
        runtime_instance_id=f"runtime-{suffix}",
        input_id=input_id,
    )


def _context(
    *,
    completion_status: str = "SATISFIED",
    error_code: str = "",
    references: tuple[EvidenceReferenceSnapshot, ...] = (),
    pending_job_ids: tuple[str, ...] = (),
    image_input_ids: tuple[str, ...] = ("image-1",),
    tool_required: bool = True,
    identity: RunIdentitySnapshot | None = None,
    sequence: int = 1,
    schema_version: int = 1,
    valid_evidence_ids: tuple[str, ...] | None = None,
    required_actions_missing: tuple[str, ...] = (),
) -> ClaimContext:
    return ClaimContext(
        schema_version=schema_version,
        identity=identity or _identity(),
        completion=CompletionDecisionSnapshot(
            completion_status=completion_status,
            completion_reason="reason",
            error_code=error_code,
            valid_evidence_ids=(
                tuple(reference.evidence_id for reference in references)
                if valid_evidence_ids is None
                else valid_evidence_ids
            ),
            required_actions_missing=required_actions_missing,
            pending_job_ids=pending_job_ids,
        ),
        tool_required=tool_required,
        input_modalities=("text", "image"),
        image_input_ids=image_input_ids,
        created_sequence=sequence,
        evidence_references=references,
    )


def _candidate(
    *claims: ClaimType,
    identity: RunIdentitySnapshot | None = None,
    sequence: int = 1,
    surface: DeliverySurface = DeliverySurface.TERMINAL_RESPONSE,
    related_job_id: str | None = None,
    payload_digest: str = "must-not-be-read",
) -> DeliveryCandidate:
    active_identity = identity or _identity()
    return DeliveryCandidate(
        candidate_id="candidate-1",
        event_binding_id=active_identity.event_binding_id,
        identity=active_identity,
        surface=surface,
        claim_types=claims,
        payload_digest=payload_digest,
        segment_index=None,
        segment_count=None,
        created_sequence=sequence,
        identity_complete=True,
        identity_matches=True,
        completion_published=True,
        completion_phase="post_completion",
        observer_status=ObserverStatus.MATCHED,
        related_job_id=related_job_id,
    )


def test_claim_type_taxonomy_is_exactly_the_frozen_thirteen() -> None:
    assert {claim.value for claim in ClaimType} == {
        "TOOL_EXECUTED",
        "TOOL_RESULT_OBTAINED",
        "SEARCH_COMPLETED",
        "IMAGE_ANALYZED",
        "MESSAGE_SENT",
        "BACKGROUND_SUBMITTED",
        "BACKGROUND_COMPLETED",
        "USER_GOAL_SATISFIED",
        "PARTIAL_RESULT",
        "FAILURE_OR_UNAVAILABLE",
        "UNKNOWN_HIGH_RISK_CLAIM",
        "SAFE_NON_EXECUTIONAL",
        "PROGRESS_ONLY",
    }
    assert ClaimType.TOOL_EXECUTED is not ClaimType.TOOL_RESULT_OBTAINED
    assert ClaimType.PARTIAL_RESULT.value == "PARTIAL_RESULT"


@pytest.mark.parametrize(
    ("claim", "kind", "reason"),
    [
        (
            ClaimType.TOOL_EXECUTED,
            "tool_execution",
            GuardReasonCode.EXECUTION_CLAIM_VERIFIED,
        ),
        (
            ClaimType.TOOL_RESULT_OBTAINED,
            "tool_result",
            GuardReasonCode.RESULT_CLAIM_VERIFIED,
        ),
        (
            ClaimType.SEARCH_COMPLETED,
            "search_result",
            GuardReasonCode.SEARCH_CLAIM_VERIFIED,
        ),
    ],
)
def test_execution_claims_require_exact_typed_evidence(
    claim: ClaimType,
    kind: str,
    reason: GuardReasonCode,
) -> None:
    decision = ClaimGuard.evaluate(
        _context(references=(_reference(kind),)),
        _candidate(claim),
    )
    assert decision.action is GuardAction.ALLOW
    assert decision.reason_code is reason


@pytest.mark.parametrize(
    "reference",
    [
        _reference("wrong_kind"),
        _reference("tool_result", suffix="foreign"),
        EvidenceReferenceSnapshot(
            evidence_id="evidence-1",
            kind="tool_result",
            trace_id="wrong-trace",
            run_id="run-1",
            runtime_instance_id="runtime-1",
            input_id="NOT_APPLICABLE",
        ),
        EvidenceReferenceSnapshot(
            evidence_id="evidence-1",
            kind="tool_result",
            trace_id="trace-1",
            run_id="wrong-run",
            runtime_instance_id="runtime-1",
            input_id="NOT_APPLICABLE",
        ),
        EvidenceReferenceSnapshot(
            evidence_id="evidence-1",
            kind="tool_result",
            trace_id="trace-1",
            run_id="run-1",
            runtime_instance_id="wrong-runtime",
            input_id="NOT_APPLICABLE",
        ),
    ],
)
def test_missing_foreign_or_wrong_evidence_fails_closed(
    reference: EvidenceReferenceSnapshot,
) -> None:
    decision = ClaimGuard.evaluate(
        _context(references=(reference,)),
        _candidate(ClaimType.TOOL_RESULT_OBTAINED),
    )
    assert decision.action is GuardAction.DEFER_TO_LATER_GATE
    assert decision.reason_code is GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED


def test_duplicate_evidence_is_deterministic_and_does_not_change_result() -> None:
    reference = _reference("tool_result")
    single = ClaimGuard.evaluate(
        _context(references=(reference,)),
        _candidate(ClaimType.TOOL_RESULT_OBTAINED),
    )
    duplicate = ClaimGuard.evaluate(
        _context(references=(reference, reference)),
        _candidate(ClaimType.TOOL_RESULT_OBTAINED),
    )
    assert single == duplicate


def test_conflicting_duplicate_evidence_is_input_invalid_and_order_independent() -> (
    None
):
    exact = _reference("tool_result")
    conflict = _reference("search_result")
    decisions = {
        ClaimGuard.evaluate(
            _context(references=order),
            _candidate(ClaimType.TOOL_RESULT_OBTAINED),
        )
        for order in ((exact, conflict), (conflict, exact))
    }
    assert len(decisions) == 1
    decision = decisions.pop()
    assert decision.action is GuardAction.INSUFFICIENT_INPUT
    assert decision.reason_code is GuardReasonCode.INPUT_INVALID


@pytest.mark.parametrize(
    ("references", "valid_ids"),
    [
        ((_reference("tool_result"),), ()),
        ((_reference("result"),), ("evidence-1",)),
        ((_reference("tool_result", input_id=""),), ("evidence-1",)),
    ],
)
def test_membership_alias_and_input_mismatch_fail_closed(
    references: tuple[EvidenceReferenceSnapshot, ...],
    valid_ids: tuple[str, ...],
) -> None:
    decision = ClaimGuard.evaluate(
        _context(references=references, valid_evidence_ids=valid_ids),
        _candidate(ClaimType.TOOL_RESULT_OBTAINED),
    )
    assert decision.action is GuardAction.DEFER_TO_LATER_GATE
    assert decision.reason_code is GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED


def test_image_claim_requires_matching_image_input() -> None:
    wrong = ClaimGuard.evaluate(
        _context(references=(_reference("image_analysis", input_id="other"),)),
        _candidate(ClaimType.IMAGE_ANALYZED),
    )
    exact = ClaimGuard.evaluate(
        _context(references=(_reference("image_analysis", input_id="image-1"),)),
        _candidate(ClaimType.IMAGE_ANALYZED),
    )
    assert wrong.reason_code is GuardReasonCode.VISUAL_EVIDENCE_REQUIRED
    assert exact.action is GuardAction.ALLOW


@pytest.mark.parametrize(
    ("claim", "kind", "status", "input_id", "expected_action"),
    [
        (
            ClaimType.TOOL_EXECUTED,
            "tool_execution",
            "SATISFIED",
            "NOT_APPLICABLE",
            GuardAction.ALLOW,
        ),
        (
            ClaimType.TOOL_RESULT_OBTAINED,
            "tool_result",
            "PARTIAL",
            "NOT_APPLICABLE",
            GuardAction.ALLOW,
        ),
        (
            ClaimType.SEARCH_COMPLETED,
            "search_result",
            "SATISFIED",
            "NOT_APPLICABLE",
            GuardAction.ALLOW,
        ),
        (
            ClaimType.IMAGE_ANALYZED,
            "image_analysis",
            "PARTIAL",
            "image-1",
            GuardAction.ALLOW,
        ),
        (
            ClaimType.USER_GOAL_SATISFIED,
            "tool_result",
            "SATISFIED",
            "NOT_APPLICABLE",
            GuardAction.ALLOW,
        ),
        (
            ClaimType.PARTIAL_RESULT,
            "search_result",
            "PARTIAL",
            "NOT_APPLICABLE",
            GuardAction.ALLOW_WITH_FALLBACK,
        ),
    ],
)
def test_all_evidence_backed_claims_require_valid_membership(
    claim: ClaimType,
    kind: str,
    status: str,
    input_id: str,
    expected_action: GuardAction,
) -> None:
    reference = _reference(kind, input_id=input_id)
    valid = ClaimGuard.evaluate(
        _context(completion_status=status, references=(reference,)),
        _candidate(claim),
    )
    invalid = ClaimGuard.evaluate(
        _context(
            completion_status=status,
            references=(reference,),
            valid_evidence_ids=(),
        ),
        _candidate(claim),
    )
    assert valid.action is expected_action
    assert invalid.action is GuardAction.DEFER_TO_LATER_GATE
    assert invalid.reason_code is (
        GuardReasonCode.VISUAL_EVIDENCE_REQUIRED
        if claim is ClaimType.IMAGE_ANALYZED
        else GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED
    )


def test_user_goal_satisfied_requires_exact_valid_result_reference() -> None:
    exact = ClaimGuard.evaluate(
        _context(references=(_reference("tool_result"),)),
        _candidate(ClaimType.USER_GOAL_SATISFIED),
    )
    nonempty_invalid = ClaimGuard.evaluate(
        _context(
            references=(_reference("tool_result"),),
            valid_evidence_ids=(),
        ),
        _candidate(ClaimType.USER_GOAL_SATISFIED),
    )
    wrong_kind = ClaimGuard.evaluate(
        _context(references=(_reference("tool_execution"),)),
        _candidate(ClaimType.USER_GOAL_SATISFIED),
    )
    foreign = ClaimGuard.evaluate(
        _context(references=(_reference("tool_result", suffix="foreign"),)),
        _candidate(ClaimType.USER_GOAL_SATISFIED),
    )
    assert exact.action is GuardAction.ALLOW
    assert all(
        decision.action is GuardAction.DEFER_TO_LATER_GATE
        and decision.reason_code is GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED
        for decision in (nonempty_invalid, wrong_kind, foreign)
    )


@pytest.mark.parametrize(
    "context",
    [
        _context(
            references=(_reference("tool_result"),),
            error_code="ERROR",
        ),
        _context(
            references=(_reference("tool_result"),),
            required_actions_missing=("ACTION",),
        ),
        _context(
            references=(_reference("tool_result"),),
            pending_job_ids=("job-1",),
        ),
        _context(
            completion_status="PARTIAL",
            references=(_reference("tool_result"),),
        ),
    ],
)
def test_user_goal_satisfied_rejects_incomplete_completion(
    context: ClaimContext,
) -> None:
    decision = ClaimGuard.evaluate(
        context,
        _candidate(ClaimType.USER_GOAL_SATISFIED),
    )
    assert decision.action is GuardAction.BLOCK
    assert decision.reason_code is GuardReasonCode.GOAL_UNSATISFIED


@pytest.mark.parametrize(
    ("claim", "job_id", "pending", "action"),
    [
        (
            ClaimType.BACKGROUND_SUBMITTED,
            "job-1",
            ("job-1",),
            GuardAction.ALLOW_WITH_FALLBACK,
        ),
        (
            ClaimType.BACKGROUND_COMPLETED,
            "job-1",
            ("job-1",),
            GuardAction.DEFER_TO_LATER_GATE,
        ),
        (
            ClaimType.BACKGROUND_SUBMITTED,
            "foreign",
            ("job-1",),
            GuardAction.DEFER_TO_LATER_GATE,
        ),
    ],
)
def test_background_job_exact_correlation(
    claim: ClaimType,
    job_id: str,
    pending: tuple[str, ...],
    action: GuardAction,
) -> None:
    decision = ClaimGuard.evaluate(
        _context(pending_job_ids=pending),
        _candidate(claim, related_job_id=job_id),
    )
    assert decision.action is action


def test_background_missing_job_and_non_background_job_fail_closed() -> None:
    missing = ClaimGuard.evaluate(
        _context(pending_job_ids=("job-1",)),
        _candidate(ClaimType.BACKGROUND_SUBMITTED),
    )
    unrelated = ClaimGuard.evaluate(
        _context(),
        _candidate(ClaimType.SAFE_NON_EXECUTIONAL, related_job_id="job-1"),
    )
    assert missing.reason_code is GuardReasonCode.JOB_CORRELATION_REQUIRED
    assert unrelated.reason_code is GuardReasonCode.JOB_CORRELATION_REQUIRED
    with pytest.raises(ValueError, match="related_job_id"):
        _candidate(ClaimType.BACKGROUND_SUBMITTED, related_job_id=" ")


def test_payload_digest_never_supplies_job_correlation() -> None:
    decision = ClaimGuard.evaluate(
        _context(pending_job_ids=("job-from-payload",)),
        _candidate(
            ClaimType.BACKGROUND_SUBMITTED,
            payload_digest="job-from-payload",
        ),
    )
    assert decision.reason_code is GuardReasonCode.JOB_CORRELATION_REQUIRED


def test_message_sent_always_defers_for_receipt() -> None:
    decision = ClaimGuard.evaluate(
        _context(),
        _candidate(ClaimType.MESSAGE_SENT),
    )
    assert decision.action is GuardAction.DEFER_TO_LATER_GATE
    assert decision.reason_code is GuardReasonCode.RECEIPT_REQUIRED
    assert decision.required_next_checks == (NextCheck.RECEIPT_VALIDATION,)


@pytest.mark.parametrize(
    ("context", "candidate"),
    [
        (None, _candidate(ClaimType.SAFE_NON_EXECUTIONAL)),
        (_context(), None),
        ("context", _candidate(ClaimType.SAFE_NON_EXECUTIONAL)),
        (_context(), object()),
    ],
)
def test_illegal_top_level_types_raise_type_error(
    context: object,
    candidate: object,
) -> None:
    with pytest.raises(TypeError):
        ClaimGuard.evaluate(context, candidate)  # type: ignore[arg-type]


def test_legal_schema_identity_and_generation_problems_return_decisions() -> None:
    unsupported = ClaimGuard.evaluate(
        _context(schema_version=2),
        _candidate(ClaimType.SAFE_NON_EXECUTIONAL),
    )
    foreign = ClaimGuard.evaluate(
        _context(),
        _candidate(ClaimType.SAFE_NON_EXECUTIONAL, identity=_identity("2")),
    )
    generation = ClaimGuard.evaluate(
        _context(),
        _candidate(ClaimType.SAFE_NON_EXECUTIONAL, sequence=2),
    )
    assert unsupported.action is GuardAction.INSUFFICIENT_INPUT
    assert foreign.action is GuardAction.INVALID_CONTEXT
    assert generation.action is GuardAction.INVALID_CONTEXT
    assert all(
        isinstance(decision.claim_type, ClaimType)
        for decision in (unsupported, foreign, generation)
    )


def test_failure_partial_safe_and_progress_rules() -> None:
    failure = ClaimGuard.evaluate(
        _context(completion_status="TIMEOUT", error_code="TIMEOUT"),
        _candidate(ClaimType.FAILURE_OR_UNAVAILABLE),
    )
    partial = ClaimGuard.evaluate(
        _context(
            completion_status="PARTIAL",
            references=(_reference("tool_result"),),
        ),
        _candidate(ClaimType.PARTIAL_RESULT),
    )
    safe = ClaimGuard.evaluate(
        _context(tool_required=False),
        _candidate(ClaimType.SAFE_NON_EXECUTIONAL),
    )
    progress = ClaimGuard.evaluate(
        _context(),
        _candidate(
            ClaimType.PROGRESS_ONLY,
            surface=DeliverySurface.PROGRESS_TELEMETRY,
        ),
    )
    assert [decision.action for decision in (failure, partial, safe, progress)] == [
        GuardAction.ALLOW,
        GuardAction.ALLOW_WITH_FALLBACK,
        GuardAction.ALLOW,
        GuardAction.ALLOW,
    ]


def test_multi_claim_order_and_repeated_evaluation_are_deterministic() -> None:
    context = _context()
    results = {
        ClaimGuard.evaluate(context, _candidate(*order))
        for order in permutations(
            (
                ClaimType.SAFE_NON_EXECUTIONAL,
                ClaimType.MESSAGE_SENT,
                ClaimType.UNKNOWN_HIGH_RISK_CLAIM,
            )
        )
    }
    assert len(results) == 1
    decision = results.pop()
    assert decision.action is GuardAction.BLOCK
    assert decision.claim_type is ClaimType.UNKNOWN_HIGH_RISK_CLAIM
    assert decision == ClaimGuard.evaluate(
        context,
        _candidate(
            ClaimType.SAFE_NON_EXECUTIONAL,
            ClaimType.MESSAGE_SENT,
            ClaimType.UNKNOWN_HIGH_RISK_CLAIM,
        ),
    )


def test_inputs_and_outputs_are_frozen_and_pure() -> None:
    context = _context(references=(_reference("tool_result"),))
    candidate = _candidate(ClaimType.TOOL_RESULT_OBTAINED)
    before = (context, candidate)
    decision = ClaimGuard.evaluate(context, candidate)

    assert (context, candidate) == before
    assert isinstance(decision, ClaimGuardDecision)
    assert not hasattr(decision, "__dict__")
    assert decision.context_match is ContextMatchStatus.MATCHED
    with pytest.raises(FrozenInstanceError):
        decision.action = GuardAction.BLOCK  # type: ignore[misc]
