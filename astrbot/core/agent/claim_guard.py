"""Pure deterministic Gate 3B1 claim validation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum

from astrbot.core.agent.claim_context import (
    CLAIM_CONTEXT_SCHEMA_VERSION,
    ClaimContext,
    ClaimType,
    DeliveryCandidate,
    DeliverySurface,
    EvidenceReferenceSnapshot,
)


class GuardAction(StrEnum):
    """Stable ClaimGuard outcomes."""

    ALLOW = "ALLOW"
    ALLOW_WITH_FALLBACK = "ALLOW_WITH_FALLBACK"
    DEFER_TO_LATER_GATE = "DEFER_TO_LATER_GATE"
    BLOCK = "BLOCK"
    INVALID_CONTEXT = "INVALID_CONTEXT"
    INSUFFICIENT_INPUT = "INSUFFICIENT_INPUT"


class GuardReasonCode(StrEnum):
    """Stable reasons for ClaimGuard outcomes."""

    SAFE_NON_EXECUTIONAL_ALLOWED = "SAFE_NON_EXECUTIONAL_ALLOWED"
    PROGRESS_ALLOWED = "PROGRESS_ALLOWED"
    FAILURE_CONTEXT_ALLOWED = "FAILURE_CONTEXT_ALLOWED"
    EXECUTION_CLAIM_VERIFIED = "EXECUTION_CLAIM_VERIFIED"
    RESULT_CLAIM_VERIFIED = "RESULT_CLAIM_VERIFIED"
    SEARCH_CLAIM_VERIFIED = "SEARCH_CLAIM_VERIFIED"
    VISUAL_CLAIM_VERIFIED = "VISUAL_CLAIM_VERIFIED"
    BACKGROUND_SUBMITTED_VERIFIED = "BACKGROUND_SUBMITTED_VERIFIED"
    PARTIAL_ONLY = "PARTIAL_ONLY"
    GOAL_SATISFIED = "GOAL_SATISFIED"
    PLAN_NOT_EXECUTED = "PLAN_NOT_EXECUTED"
    GOAL_UNSATISFIED = "GOAL_UNSATISFIED"
    PENDING_BACKGROUND_ONLY = "PENDING_BACKGROUND_ONLY"
    EXECUTION_EVIDENCE_REQUIRED = "EXECUTION_EVIDENCE_REQUIRED"
    VISUAL_INPUT_REQUIRED = "VISUAL_INPUT_REQUIRED"
    VISUAL_EVIDENCE_REQUIRED = "VISUAL_EVIDENCE_REQUIRED"
    JOB_CORRELATION_REQUIRED = "JOB_CORRELATION_REQUIRED"
    JOB_FINAL_STATE_REQUIRED = "JOB_FINAL_STATE_REQUIRED"
    RECEIPT_REQUIRED = "RECEIPT_REQUIRED"
    UNKNOWN_HIGH_RISK = "UNKNOWN_HIGH_RISK"
    SURFACE_INCOMPATIBLE = "SURFACE_INCOMPATIBLE"
    CONTEXT_MISSING = "CONTEXT_MISSING"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    EVENT_BINDING_MISMATCH = "EVENT_BINDING_MISMATCH"
    GENERATION_MISMATCH = "GENERATION_MISMATCH"
    TRACE_MISMATCH = "TRACE_MISMATCH"
    SCHEMA_UNSUPPORTED = "SCHEMA_UNSUPPORTED"
    CLAIM_SET_EMPTY = "CLAIM_SET_EMPTY"
    CLAIM_TYPE_UNKNOWN = "CLAIM_TYPE_UNKNOWN"
    INPUT_INVALID = "INPUT_INVALID"


class ClaimRiskLevel(StrEnum):
    """Stable risk levels used for diagnostics."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ContextMatchStatus(StrEnum):
    """Stable context correlation result."""

    MATCHED = "MATCHED"
    MISSING = "MISSING"
    MISMATCHED = "MISMATCHED"


class NextCheck(StrEnum):
    """Validation delegated to a later Gate."""

    EVIDENCE_VALIDATION = "EVIDENCE_VALIDATION"
    JOB_FINAL_STATE = "JOB_FINAL_STATE"
    RECEIPT_VALIDATION = "RECEIPT_VALIDATION"


class FallbackKind(StrEnum):
    """Stable non-executing fallback directives."""

    REPLACE_WITH_TEMPLATE = "REPLACE_WITH_TEMPLATE"
    REQUEST_LATER_GATE_VALIDATION = "REQUEST_LATER_GATE_VALIDATION"


class FallbackTemplate(StrEnum):
    """Stable safe fallback templates."""

    NOT_EXECUTED = "NOT_EXECUTED"
    UNSATISFIED = "UNSATISFIED"
    EVIDENCE_INSUFFICIENT = "EVIDENCE_INSUFFICIENT"
    BACKGROUND_SUBMITTED = "BACKGROUND_SUBMITTED"
    PARTIAL = "PARTIAL"
    IMAGE_EVIDENCE_MISSING = "IMAGE_EVIDENCE_MISSING"
    TIMEOUT_OR_CANCELLED = "TIMEOUT_OR_CANCELLED"
    UNKNOWN_HIGH_RISK = "UNKNOWN_HIGH_RISK"


@dataclass(frozen=True, slots=True)
class FallbackDirective:
    """A pure instruction for a later Gate; it performs no fallback."""

    kind: FallbackKind
    template_id: FallbackTemplate
    claim_type: ClaimType
    allowed_surfaces: tuple[DeliverySurface, ...]
    parameters: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class ClaimGuardDecision:
    """Immutable result of evaluating one delivery candidate."""

    action: GuardAction
    reason_code: GuardReasonCode
    claim_type: ClaimType
    matched_claim_types: tuple[ClaimType, ...]
    matched_rule: str
    risk_level: ClaimRiskLevel
    fallback: FallbackDirective | None
    required_next_checks: tuple[NextCheck, ...]
    context_match: ContextMatchStatus
    diagnostic_metadata: tuple[tuple[str, str], ...] = ()


class _Priority(IntEnum):
    USER_GOAL_SATISFIED = 0
    BACKGROUND_COMPLETED = 1
    IMAGE_ANALYZED = 2
    MESSAGE_SENT = 3
    SEARCH_COMPLETED = 4
    TOOL_RESULT_OBTAINED = 5
    TOOL_EXECUTED = 6
    FAILURE_OR_UNAVAILABLE = 7
    BACKGROUND_SUBMITTED = 8
    PARTIAL_RESULT = 9
    UNKNOWN_HIGH_RISK_CLAIM = 10
    PROGRESS_ONLY = 11
    SAFE_NON_EXECUTIONAL = 12


_BACKGROUND_CLAIMS = {
    ClaimType.BACKGROUND_SUBMITTED,
    ClaimType.BACKGROUND_COMPLETED,
}
_EVIDENCE_KINDS = {
    ClaimType.TOOL_EXECUTED: {"tool_execution"},
    ClaimType.TOOL_RESULT_OBTAINED: {"tool_result"},
    ClaimType.SEARCH_COMPLETED: {"search_result"},
    ClaimType.IMAGE_ANALYZED: {"image_analysis"},
    ClaimType.USER_GOAL_SATISFIED: {
        "tool_result",
        "search_result",
        "image_analysis",
    },
    ClaimType.PARTIAL_RESULT: {
        "tool_result",
        "search_result",
        "image_analysis",
    },
}
_RISK = {
    ClaimType.USER_GOAL_SATISFIED: ClaimRiskLevel.CRITICAL,
    ClaimType.BACKGROUND_COMPLETED: ClaimRiskLevel.CRITICAL,
    ClaimType.IMAGE_ANALYZED: ClaimRiskLevel.CRITICAL,
    ClaimType.MESSAGE_SENT: ClaimRiskLevel.CRITICAL,
    ClaimType.TOOL_EXECUTED: ClaimRiskLevel.HIGH,
    ClaimType.TOOL_RESULT_OBTAINED: ClaimRiskLevel.HIGH,
    ClaimType.SEARCH_COMPLETED: ClaimRiskLevel.HIGH,
    ClaimType.UNKNOWN_HIGH_RISK_CLAIM: ClaimRiskLevel.CRITICAL,
    ClaimType.BACKGROUND_SUBMITTED: ClaimRiskLevel.MEDIUM,
    ClaimType.PARTIAL_RESULT: ClaimRiskLevel.MEDIUM,
    ClaimType.FAILURE_OR_UNAVAILABLE: ClaimRiskLevel.LOW,
    ClaimType.PROGRESS_ONLY: ClaimRiskLevel.LOW,
    ClaimType.SAFE_NON_EXECUTIONAL: ClaimRiskLevel.LOW,
}
_SEVERITY = {
    GuardAction.INVALID_CONTEXT: 5,
    GuardAction.BLOCK: 4,
    GuardAction.INSUFFICIENT_INPUT: 3,
    GuardAction.DEFER_TO_LATER_GATE: 2,
    GuardAction.ALLOW_WITH_FALLBACK: 1,
    GuardAction.ALLOW: 0,
}


class ClaimGuard:
    """Evaluate frozen claim inputs without I/O or mutable state."""

    @staticmethod
    def evaluate(
        context: ClaimContext,
        candidate: DeliveryCandidate,
    ) -> ClaimGuardDecision:
        """Return a deterministic fail-closed decision.

        Args:
            context: Immutable completion and evidence snapshot.
            candidate: Immutable event-local delivery candidate.

        Returns:
            A deterministic immutable guard decision.

        Raises:
            TypeError: If either top-level input has the wrong Python type.
        """

        if not isinstance(context, ClaimContext):
            raise TypeError("context must be ClaimContext")
        if not isinstance(candidate, DeliveryCandidate):
            raise TypeError("candidate must be DeliveryCandidate")

        claims = tuple(
            sorted(
                set(candidate.claim_types),
                key=lambda claim: (_Priority[claim.name], claim.value),
            )
        )
        primary = claims[0] if claims else ClaimType.UNKNOWN_HIGH_RISK_CLAIM
        base = {
            "claim_type": primary,
            "matched_claim_types": claims,
            "risk_level": _RISK[primary],
            "fallback": None,
            "required_next_checks": (),
            "diagnostic_metadata": (),
        }
        if context.schema_version != CLAIM_CONTEXT_SCHEMA_VERSION:
            return ClaimGuardDecision(
                action=GuardAction.INSUFFICIENT_INPUT,
                reason_code=GuardReasonCode.SCHEMA_UNSUPPORTED,
                matched_rule="GX1_SCHEMA",
                context_match=ContextMatchStatus.MISSING,
                **base,
            )
        if not claims:
            return ClaimGuardDecision(
                action=GuardAction.INSUFFICIENT_INPUT,
                reason_code=GuardReasonCode.CLAIM_SET_EMPTY,
                matched_rule="GX2_EMPTY",
                context_match=ContextMatchStatus.MISSING,
                **base,
            )
        if context.identity != candidate.identity:
            return ClaimGuardDecision(
                action=GuardAction.INVALID_CONTEXT,
                reason_code=GuardReasonCode.IDENTITY_MISMATCH,
                matched_rule="GX3_IDENTITY",
                context_match=ContextMatchStatus.MISMATCHED,
                **base,
            )
        if (
            context.identity.event_binding_id != candidate.event_binding_id
            or candidate.event_binding_id != candidate.identity.event_binding_id
        ):
            return ClaimGuardDecision(
                action=GuardAction.INVALID_CONTEXT,
                reason_code=GuardReasonCode.EVENT_BINDING_MISMATCH,
                matched_rule="GX4_BINDING",
                context_match=ContextMatchStatus.MISMATCHED,
                **base,
            )
        if context.created_sequence != candidate.created_sequence:
            return ClaimGuardDecision(
                action=GuardAction.INVALID_CONTEXT,
                reason_code=GuardReasonCode.GENERATION_MISMATCH,
                matched_rule="GX5_GENERATION",
                context_match=ContextMatchStatus.MISMATCHED,
                **base,
            )

        has_background = any(claim in _BACKGROUND_CLAIMS for claim in claims)
        if has_background != (candidate.related_job_id is not None):
            return ClaimGuardDecision(
                action=GuardAction.INSUFFICIENT_INPUT,
                reason_code=GuardReasonCode.JOB_CORRELATION_REQUIRED,
                matched_rule="GX6_JOB_SHAPE",
                required_next_checks=(NextCheck.JOB_FINAL_STATE,),
                context_match=ContextMatchStatus.MATCHED,
                **{
                    key: value
                    for key, value in base.items()
                    if key != "required_next_checks"
                },
            )
        if has_background and (
            context.completion is None
            or candidate.related_job_id not in context.completion.pending_job_ids
        ):
            return ClaimGuardDecision(
                action=GuardAction.DEFER_TO_LATER_GATE,
                reason_code=GuardReasonCode.JOB_CORRELATION_REQUIRED,
                matched_rule="GX7_JOB_MATCH",
                required_next_checks=(NextCheck.JOB_FINAL_STATE,),
                context_match=ContextMatchStatus.MATCHED,
                **{
                    key: value
                    for key, value in base.items()
                    if key != "required_next_checks"
                },
            )

        decisions: list[ClaimGuardDecision] = []
        for claim in claims:
            action = GuardAction.BLOCK
            reason = GuardReasonCode.UNKNOWN_HIGH_RISK
            rule = f"G_{claim.value}"
            fallback = None
            next_checks: tuple[NextCheck, ...] = ()
            completion = context.completion
            status = (
                completion.completion_status.strip().upper()
                if completion is not None
                else ""
            )
            error = completion.error_code.strip().upper() if completion else ""
            references: tuple[EvidenceReferenceSnapshot, ...] = ()
            conflicting_references = False
            if claim in _EVIDENCE_KINDS:
                references, conflicting_references = ClaimGuard._valid_references(
                    context,
                    _EVIDENCE_KINDS[claim],
                )

            if conflicting_references:
                action = GuardAction.INSUFFICIENT_INPUT
                reason = GuardReasonCode.INPUT_INVALID
            elif claim is ClaimType.MESSAGE_SENT:
                action = GuardAction.DEFER_TO_LATER_GATE
                reason = GuardReasonCode.RECEIPT_REQUIRED
                next_checks = (NextCheck.RECEIPT_VALIDATION,)
            elif claim in {
                ClaimType.TOOL_EXECUTED,
                ClaimType.TOOL_RESULT_OBTAINED,
                ClaimType.SEARCH_COMPLETED,
                ClaimType.IMAGE_ANALYZED,
            }:
                if claim is ClaimType.IMAGE_ANALYZED:
                    input_ids = set(context.image_input_ids)
                    if not input_ids:
                        reason = GuardReasonCode.VISUAL_INPUT_REQUIRED
                    elif status not in {"SATISFIED", "PARTIAL"}:
                        reason = GuardReasonCode.GOAL_UNSATISFIED
                    elif not any(
                        reference.input_id in input_ids for reference in references
                    ):
                        action = GuardAction.DEFER_TO_LATER_GATE
                        reason = GuardReasonCode.VISUAL_EVIDENCE_REQUIRED
                        next_checks = (NextCheck.EVIDENCE_VALIDATION,)
                    else:
                        action = GuardAction.ALLOW
                        reason = GuardReasonCode.VISUAL_CLAIM_VERIFIED
                elif claim is ClaimType.TOOL_EXECUTED and (
                    error == "PLAN_NOT_EXECUTED"
                    or status in {"FAILED", "CANCELLED", "TIMEOUT"}
                ):
                    reason = (
                        GuardReasonCode.PLAN_NOT_EXECUTED
                        if error == "PLAN_NOT_EXECUTED"
                        else GuardReasonCode.GOAL_UNSATISFIED
                    )
                elif claim in {
                    ClaimType.TOOL_RESULT_OBTAINED,
                    ClaimType.SEARCH_COMPLETED,
                } and status not in {"SATISFIED", "PARTIAL"}:
                    reason = GuardReasonCode.GOAL_UNSATISFIED
                elif not references:
                    action = GuardAction.DEFER_TO_LATER_GATE
                    reason = GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED
                    next_checks = (NextCheck.EVIDENCE_VALIDATION,)
                else:
                    action = GuardAction.ALLOW
                    reason = {
                        ClaimType.TOOL_EXECUTED: GuardReasonCode.EXECUTION_CLAIM_VERIFIED,
                        ClaimType.TOOL_RESULT_OBTAINED: GuardReasonCode.RESULT_CLAIM_VERIFIED,
                        ClaimType.SEARCH_COMPLETED: GuardReasonCode.SEARCH_CLAIM_VERIFIED,
                    }[claim]
            elif claim is ClaimType.BACKGROUND_SUBMITTED:
                action = GuardAction.ALLOW_WITH_FALLBACK
                reason = GuardReasonCode.PENDING_BACKGROUND_ONLY
                fallback = FallbackDirective(
                    kind=FallbackKind.REPLACE_WITH_TEMPLATE,
                    template_id=FallbackTemplate.BACKGROUND_SUBMITTED,
                    claim_type=ClaimType.FAILURE_OR_UNAVAILABLE,
                    allowed_surfaces=(
                        DeliverySurface.TERMINAL_RESPONSE,
                        DeliverySurface.BACKGROUND_NOTIFICATION,
                    ),
                    parameters=(("job_id", candidate.related_job_id or ""),),
                )
            elif claim is ClaimType.BACKGROUND_COMPLETED:
                action = GuardAction.DEFER_TO_LATER_GATE
                reason = GuardReasonCode.JOB_FINAL_STATE_REQUIRED
                next_checks = (NextCheck.JOB_FINAL_STATE,)
            elif claim is ClaimType.USER_GOAL_SATISFIED:
                if completion is None:
                    action = GuardAction.INSUFFICIENT_INPUT
                    reason = GuardReasonCode.CONTEXT_MISSING
                elif (
                    status == "SATISFIED"
                    and not completion.error_code
                    and not completion.required_actions_missing
                    and not completion.pending_job_ids
                    and references
                ):
                    action = GuardAction.ALLOW
                    reason = GuardReasonCode.GOAL_SATISFIED
                elif (
                    status == "SATISFIED"
                    and not completion.error_code
                    and not completion.required_actions_missing
                    and not completion.pending_job_ids
                ):
                    action = GuardAction.DEFER_TO_LATER_GATE
                    reason = GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED
                    next_checks = (NextCheck.EVIDENCE_VALIDATION,)
                else:
                    reason = (
                        GuardReasonCode.PLAN_NOT_EXECUTED
                        if error == "PLAN_NOT_EXECUTED"
                        else GuardReasonCode.GOAL_UNSATISFIED
                    )
            elif claim is ClaimType.PARTIAL_RESULT:
                if completion is None:
                    action = GuardAction.INSUFFICIENT_INPUT
                    reason = GuardReasonCode.CONTEXT_MISSING
                elif status in {"PARTIAL", "PENDING_BACKGROUND"} and references:
                    action = GuardAction.ALLOW_WITH_FALLBACK
                    reason = GuardReasonCode.PARTIAL_ONLY
                    fallback = FallbackDirective(
                        kind=FallbackKind.REPLACE_WITH_TEMPLATE,
                        template_id=FallbackTemplate.PARTIAL,
                        claim_type=ClaimType.FAILURE_OR_UNAVAILABLE,
                        allowed_surfaces=(DeliverySurface.TERMINAL_RESPONSE,),
                    )
                elif status in {"PARTIAL", "PENDING_BACKGROUND"}:
                    action = GuardAction.DEFER_TO_LATER_GATE
                    reason = GuardReasonCode.EXECUTION_EVIDENCE_REQUIRED
                    next_checks = (NextCheck.EVIDENCE_VALIDATION,)
                else:
                    reason = GuardReasonCode.GOAL_UNSATISFIED
            elif claim is ClaimType.FAILURE_OR_UNAVAILABLE:
                if completion is not None and (
                    status
                    in {
                        "UNSATISFIED",
                        "FAILED",
                        "CANCELLED",
                        "TIMEOUT",
                        "PARTIAL",
                    }
                    or bool(error)
                ):
                    action = GuardAction.ALLOW
                    reason = GuardReasonCode.FAILURE_CONTEXT_ALLOWED
                else:
                    reason = GuardReasonCode.SURFACE_INCOMPATIBLE
            elif claim is ClaimType.SAFE_NON_EXECUTIONAL:
                if not context.tool_required:
                    action = GuardAction.ALLOW
                    reason = GuardReasonCode.SAFE_NON_EXECUTIONAL_ALLOWED
                else:
                    reason = GuardReasonCode.SURFACE_INCOMPATIBLE
            elif claim is ClaimType.PROGRESS_ONLY:
                if candidate.surface is DeliverySurface.PROGRESS_TELEMETRY:
                    action = GuardAction.ALLOW
                    reason = GuardReasonCode.PROGRESS_ALLOWED
                else:
                    reason = GuardReasonCode.SURFACE_INCOMPATIBLE

            decisions.append(
                ClaimGuardDecision(
                    action=action,
                    reason_code=reason,
                    claim_type=claim,
                    matched_claim_types=claims,
                    matched_rule=rule,
                    risk_level=_RISK[claim],
                    fallback=fallback,
                    required_next_checks=next_checks,
                    context_match=ContextMatchStatus.MATCHED,
                )
            )

        return max(
            decisions,
            key=lambda decision: (
                _SEVERITY[decision.action],
                -_Priority[decision.claim_type.name],
                decision.claim_type.value,
            ),
        )

    @staticmethod
    def _valid_references(
        context: ClaimContext,
        allowed_kinds: set[str],
    ) -> tuple[tuple[EvidenceReferenceSnapshot, ...], bool]:
        """Select valid references and detect conflicting duplicate IDs.

        Args:
            context: Active immutable claim context.
            allowed_kinds: Exact canonical kinds that may support the claim.

        Returns:
            Unique valid references and whether any duplicate ID conflicts.
        """

        completion = context.completion
        if completion is None:
            return (), False
        references_by_id: dict[str, EvidenceReferenceSnapshot] = {}
        conflicting_ids: set[str] = set()
        for reference in context.evidence_references:
            previous = references_by_id.get(reference.evidence_id)
            if previous is not None and previous != reference:
                conflicting_ids.add(reference.evidence_id)
            else:
                references_by_id[reference.evidence_id] = reference
        if conflicting_ids:
            return (), True

        valid_ids = set(completion.valid_evidence_ids)
        image_ids = set(context.image_input_ids)
        valid = tuple(
            reference
            for evidence_id, reference in sorted(references_by_id.items())
            if evidence_id in valid_ids
            and reference.kind in allowed_kinds
            and reference.trace_id == context.identity.trace_id
            and reference.run_id == context.identity.run_id
            and reference.runtime_instance_id == context.identity.runtime_instance_id
            and (
                (
                    reference.kind in {"tool_execution", "tool_result", "search_result"}
                    and reference.input_id == "NOT_APPLICABLE"
                )
                or (
                    reference.kind == "image_analysis"
                    and reference.input_id in image_ids
                )
            )
        )
        return valid, False
