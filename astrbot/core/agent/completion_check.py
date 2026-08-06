"""Pure run-level completion checks for Agent executions.

Gate 3A intentionally validates only Run-level invariants because the current
execution plan and evidence schema do not provide stable logical step IDs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

VALID_FRESHNESS_VALUES = frozenset({"live"})
INVALID_FRESHNESS_VALUES = frozenset(
    {"", "empty", "invalid", "stale", "unavailable", "unverified", "unknown"}
)


def _normalize_result_valid(value: object) -> bool:
    """Normalize a persisted result-valid flag conservatively.

    Args:
        value: Raw value from an existing trace snapshot.

    Returns:
        True only for explicit boolean, integer, or string true values.
    """

    if type(value) is bool:
        return value
    if type(value) is int:
        return value == 1
    if type(value) is str:
        return value.strip().lower() in {"1", "true"}
    return False


def _normalize_freshness(value: object) -> str:
    """Normalize an Evidence freshness label against the writer value domain.

    Args:
        value: Raw freshness value from an existing trace snapshot.

    Returns:
        The normalized allowed label, or an empty string when it is not valid.
    """

    if type(value) is not str:
        return ""
    normalized = value.strip().lower()
    return normalized if normalized in VALID_FRESHNESS_VALUES else ""


@dataclass(frozen=True, slots=True)
class AttemptSnapshot:
    """Immutable ToolAttempt facts used by the completion check."""

    attempt_id: str
    trace_id: str
    run_id: str
    runtime_instance_id: str
    execution_status: str
    result_status: str
    result_valid: bool
    delivery_status: str = ""


@dataclass(frozen=True, slots=True)
class EvidenceSnapshot:
    """Immutable Evidence facts used by the completion check."""

    evidence_id: str
    attempt_id: str
    trace_id: str
    freshness: str
    confidence: float | None = None
    valid: bool = False


@dataclass(frozen=True, slots=True)
class CompletionCheckInput:
    """Immutable input for one Run-level completion decision."""

    tool_required: bool
    trace_id: str
    run_id: str
    runtime_instance_id: str
    attempts: tuple[AttemptSnapshot, ...]
    evidence: tuple[EvidenceSnapshot, ...]
    hard_terminal_status: str | None
    background_submission: bool
    pending_job_ids: tuple[str, ...]
    direct_send_confirmed: bool = False


@dataclass(frozen=True, slots=True)
class CompletionCheckResult:
    """Conservative Run-level completion decision."""

    completion_status: str
    completion_reason: str
    error_code: str
    valid_evidence_ids: tuple[str, ...]
    required_actions_missing: tuple[str, ...]
    pending_job_ids: tuple[str, ...]


def snapshots_from_trace(
    trace: dict[str, Any] | None,
) -> tuple[tuple[AttemptSnapshot, ...], tuple[EvidenceSnapshot, ...]]:
    """Convert an existing store trace response into immutable snapshots.

    This adapter is deliberately pure and accepts already-read records. It does
    not access an evidence store or any mutable Runner/Coordinator state.

    Args:
        trace: Result returned by ``AgentEvidenceStore.get_trace``.

    Returns:
        Immutable Attempt and Evidence snapshots.
    """

    trace = trace or {}
    attempts = tuple(
        AttemptSnapshot(
            attempt_id=str(item.get("attempt_id", "") or ""),
            trace_id=str(item.get("trace_id", "") or ""),
            run_id=str(item.get("run_id", "") or ""),
            runtime_instance_id=str(item.get("runtime_instance_id", "") or ""),
            execution_status=str(item.get("execution_status", "") or ""),
            result_status=str(item.get("result_status", "") or ""),
            result_valid=_normalize_result_valid(item.get("result_valid", False)),
            delivery_status=str(item.get("delivery_status", "") or ""),
        )
        for item in trace.get("attempts", ())
    )
    evidence = tuple(
        EvidenceSnapshot(
            evidence_id=str(item.get("evidence_id", "") or ""),
            attempt_id=str(item.get("attempt_id", "") or ""),
            trace_id=str(item.get("trace_id", "") or ""),
            freshness=_normalize_freshness(item.get("freshness")),
            confidence=(
                float(item["confidence"])
                if item.get("confidence") is not None
                else None
            ),
            valid=(
                bool(str(item.get("content_hash", "") or "").strip())
                and float(item.get("confidence", 0.0) or 0.0) > 0.0
                and _normalize_freshness(item.get("freshness"))
                in VALID_FRESHNESS_VALUES
            ),
        )
        for item in trace.get("evidence", ())
    )
    return attempts, evidence


def check_completion(snapshot: CompletionCheckInput) -> CompletionCheckResult:
    """Compute a conservative Run-level completion decision.

    Args:
        snapshot: Immutable facts for exactly one Run identity.

    Returns:
        A deterministic completion result. The function performs no I/O and
        creates no lifecycle records.
    """

    def result(
        status: str,
        reason: str,
        error_code: str = "",
        *,
        valid_evidence_ids: tuple[str, ...] = (),
        required_actions_missing: tuple[str, ...] = (),
        pending_job_ids: tuple[str, ...] = (),
    ) -> CompletionCheckResult:
        return CompletionCheckResult(
            completion_status=status,
            completion_reason=reason,
            error_code=error_code,
            valid_evidence_ids=valid_evidence_ids,
            required_actions_missing=required_actions_missing,
            pending_job_ids=pending_job_ids,
        )

    trace_id = snapshot.trace_id.strip()
    run_id = snapshot.run_id.strip()
    runtime_instance_id = snapshot.runtime_instance_id.strip()
    if not trace_id or not run_id or not runtime_instance_id:
        return result(
            "UNSATISFIED",
            "RUN_IDENTITY_INCOMPLETE",
            "RUN_IDENTITY_INCOMPLETE",
        )

    attempt_ids: set[str] = set()
    for attempt in snapshot.attempts:
        attempt_id = attempt.attempt_id.strip()
        if (
            not attempt_id
            or attempt.trace_id.strip() != trace_id
            or attempt.run_id.strip() != run_id
            or attempt.runtime_instance_id.strip() != runtime_instance_id
        ):
            return result(
                "UNSATISFIED",
                "RUN_IDENTITY_MISMATCH",
                "RUN_IDENTITY_MISMATCH",
            )
        attempt_ids.add(attempt_id)

    valid_evidence_ids: list[str] = []
    valid_evidence_by_attempt: dict[str, list[str]] = {}
    for item in snapshot.evidence:
        evidence_id = item.evidence_id.strip()
        attempt_id = item.attempt_id.strip()
        if (
            not evidence_id
            or item.trace_id.strip() != trace_id
            or attempt_id not in attempt_ids
        ):
            return result(
                "UNSATISFIED",
                "EVIDENCE_CORRELATION_MISMATCH",
                "EVIDENCE_CORRELATION_MISMATCH",
            )
        if (
            item.valid
            and _normalize_freshness(item.freshness) in VALID_FRESHNESS_VALUES
        ):
            valid_evidence_ids.append(evidence_id)
            valid_evidence_by_attempt.setdefault(attempt_id, []).append(evidence_id)

    hard_status = str(snapshot.hard_terminal_status or "").strip().upper()
    if hard_status in {
        "CANCELLED",
        "TIMED_OUT",
        "TIMEOUT",
        "EXPIRED",
        "FAILED",
        "LLM_ERROR",
        "WATCHDOG_TERMINATED",
        "ABORTED",
        "ERROR",
    }:
        return result(
            "UNSATISFIED",
            f"HARD_TERMINAL_{hard_status}",
            hard_status,
            valid_evidence_ids=tuple(valid_evidence_ids),
        )

    if snapshot.tool_required and not snapshot.attempts:
        return result(
            "UNSATISFIED",
            "PLAN_NOT_EXECUTED",
            "PLAN_NOT_EXECUTED",
            required_actions_missing=("TOOL_ATTEMPT",),
        )

    pending_job_ids = tuple(
        dict.fromkeys(
            job_id
            for raw_job_id in snapshot.pending_job_ids
            if (job_id := str(raw_job_id).strip())
        )
    )
    if snapshot.background_submission or pending_job_ids:
        if not snapshot.background_submission or not pending_job_ids:
            return result(
                "UNSATISFIED",
                "BACKGROUND_SIGNAL_INVALID",
                "BACKGROUND_SIGNAL_INVALID",
            )
        return result(
            "PENDING_BACKGROUND",
            "BACKGROUND_JOB_SUBMITTED",
            pending_job_ids=pending_job_ids,
            valid_evidence_ids=tuple(valid_evidence_ids),
        )

    direct_sent = hard_status == "DIRECT_SENT" or any(
        attempt.execution_status.strip().lower() == "direct_sent"
        for attempt in snapshot.attempts
    )
    if direct_sent and not snapshot.direct_send_confirmed:
        return result(
            "UNSATISFIED",
            "DIRECT_SEND_UNCONFIRMED",
            "DIRECT_SEND_UNCONFIRMED",
            valid_evidence_ids=tuple(valid_evidence_ids),
            required_actions_missing=("CONFIRMED_DELIVERY_RECEIPT",),
        )

    if not snapshot.tool_required:
        return result(
            "SATISFIED",
            "TOOL_NOT_REQUIRED",
            valid_evidence_ids=tuple(valid_evidence_ids),
        )

    successful_attempts = tuple(
        attempt
        for attempt in snapshot.attempts
        if attempt.execution_status.strip().lower() == "success"
    )
    if not successful_attempts:
        failure_statuses = {
            "failed",
            "timeout",
            "timed_out",
            "expired",
            "cancelled",
            "invalid",
            "unavailable",
        }
        all_failed = all(
            attempt.execution_status.strip().lower() in failure_statuses
            for attempt in snapshot.attempts
        )
        return result(
            "UNSATISFIED",
            "REQUIRED_EXECUTION_FAILED"
            if all_failed
            else "REQUIRED_EXECUTION_INCOMPLETE",
            "REQUIRED_EXECUTION_FAILED"
            if all_failed
            else "REQUIRED_EXECUTION_INCOMPLETE",
            valid_evidence_ids=tuple(valid_evidence_ids),
        )

    qualifying_evidence_ids: list[str] = []
    for attempt in successful_attempts:
        if (
            attempt.result_valid
            and attempt.result_status.strip().lower() == "valid"
            and valid_evidence_by_attempt.get(attempt.attempt_id.strip())
        ):
            qualifying_evidence_ids.extend(
                valid_evidence_by_attempt[attempt.attempt_id.strip()]
            )

    if not qualifying_evidence_ids:
        return result(
            "UNSATISFIED",
            "VALID_EVIDENCE_REQUIRED",
            "VALID_EVIDENCE_REQUIRED",
            valid_evidence_ids=tuple(valid_evidence_ids),
            required_actions_missing=("VALID_TOOL_EVIDENCE",),
        )

    return result(
        "SATISFIED",
        "RUN_LEVEL_EVIDENCE_SUFFICIENT",
        valid_evidence_ids=tuple(dict.fromkeys(qualifying_evidence_ids)),
    )
