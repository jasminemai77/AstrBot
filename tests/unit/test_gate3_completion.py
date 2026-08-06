from __future__ import annotations

import asyncio
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from astrbot.core.agent.completion_check import (
    AttemptSnapshot,
    CompletionCheckInput,
    CompletionCheckResult,
    EvidenceSnapshot,
    check_completion,
    snapshots_from_trace,
)
from astrbot.core.agent.runners.base import RunTerminalStatus
from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
from astrbot.core.agent.tool_gateway import RunIdentity

IDENTITY = {
    "trace_id": "trace-current",
    "run_id": "run-current",
    "runtime_instance_id": "runtime-current",
}


def _attempt(**overrides) -> AttemptSnapshot:
    values = {
        **IDENTITY,
        "attempt_id": "attempt-current",
        "execution_status": "success",
        "result_status": "valid",
        "result_valid": True,
    }
    values.update(overrides)
    return AttemptSnapshot(**values)


def _evidence(**overrides) -> EvidenceSnapshot:
    values = {
        "evidence_id": "evidence-current",
        "attempt_id": "attempt-current",
        "trace_id": "trace-current",
        "freshness": "live",
        "confidence": 1.0,
        "valid": True,
    }
    values.update(overrides)
    return EvidenceSnapshot(**values)


def _input(**overrides) -> CompletionCheckInput:
    values = {
        **IDENTITY,
        "tool_required": True,
        "attempts": (_attempt(),),
        "evidence": (_evidence(),),
        "hard_terminal_status": None,
        "background_submission": False,
        "pending_job_ids": (),
        "direct_send_confirmed": False,
    }
    values.update(overrides)
    return CompletionCheckInput(**values)


def test_tool_required_without_attempt_is_plan_not_executed() -> None:
    result = check_completion(_input(attempts=(), evidence=()))
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == "PLAN_NOT_EXECUTED"
    assert result.error_code == "PLAN_NOT_EXECUTED"


def test_optional_tool_without_attempt_can_continue() -> None:
    result = check_completion(_input(tool_required=False, attempts=(), evidence=()))
    assert result.completion_status == "SATISFIED"
    assert result.completion_reason == "TOOL_NOT_REQUIRED"


@pytest.mark.parametrize(
    "status",
    ["failed", "timeout", "timed_out", "expired", "cancelled"],
)
def test_all_required_attempts_failed_is_unsatisfied(status: str) -> None:
    result = check_completion(
        _input(
            attempts=(
                _attempt(
                    execution_status=status,
                    result_status="invalid",
                    result_valid=False,
                ),
            ),
            evidence=(),
        )
    )
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == "REQUIRED_EXECUTION_FAILED"


def test_successful_attempt_with_result_valid_false_is_unsatisfied() -> None:
    result = check_completion(_input(attempts=(_attempt(result_valid=False),)))
    assert result.completion_status == "UNSATISFIED"


def test_successful_attempt_without_evidence_is_unsatisfied() -> None:
    result = check_completion(_input(evidence=()))
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == "VALID_EVIDENCE_REQUIRED"


@pytest.mark.parametrize(
    "freshness", ["invalid", "stale", "unavailable", "empty", "unverified"]
)
def test_successful_attempt_with_invalid_evidence_is_unsatisfied(
    freshness: str,
) -> None:
    result = check_completion(_input(evidence=(_evidence(freshness=freshness),)))
    assert result.completion_status == "UNSATISFIED"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        (None, False),
        ("1", True),
        (" true ", True),
        ("TRUE", True),
        ("0", False),
        ("false", False),
        ("False", False),
        ("", False),
        ("   ", False),
        ("yes", False),
        ("no", False),
        ("2", False),
        (-1, False),
        ([], False),
        ({}, False),
        (float("nan"), False),
        (object(), False),
    ],
)
def test_result_valid_normalization(raw: object, expected: bool) -> None:
    attempts, evidence = snapshots_from_trace(
        {
            "attempts": [
                {
                    **IDENTITY,
                    "attempt_id": "attempt-current",
                    "execution_status": "success",
                    "result_status": "valid",
                    "result_valid": raw,
                }
            ],
            "evidence": [
                {
                    "evidence_id": "evidence-current",
                    "attempt_id": "attempt-current",
                    "trace_id": "trace-current",
                    "freshness": "live",
                    "confidence": 1.0,
                    "content_hash": "hash",
                }
            ],
        }
    )

    assert attempts[0].result_valid is expected
    result = check_completion(_input(attempts=attempts, evidence=evidence))
    expected_status = "SATISFIED" if expected else "UNSATISFIED"
    assert result.completion_status == expected_status


@pytest.mark.parametrize(
    ("raw", "expected_freshness", "expected_valid"),
    [
        ("live", "live", True),
        (" Live ", "live", True),
        ("LIVE", "live", True),
        (None, "", False),
        ("", "", False),
        ("   ", "", False),
        ("unknown", "", False),
        ("stale", "", False),
        ("invalid", "", False),
        ("unavailable", "", False),
        ("empty", "", False),
        ("unverified", "", False),
        ("novel-value", "", False),
        ([], "", False),
        ({}, "", False),
        (object(), "", False),
    ],
)
def test_freshness_normalization(
    raw: object,
    expected_freshness: str,
    expected_valid: bool,
) -> None:
    attempts, evidence = snapshots_from_trace(
        {
            "attempts": [
                {
                    **IDENTITY,
                    "attempt_id": "attempt-current",
                    "execution_status": "success",
                    "result_status": "valid",
                    "result_valid": True,
                }
            ],
            "evidence": [
                {
                    "evidence_id": "evidence-current",
                    "attempt_id": "attempt-current",
                    "trace_id": "trace-current",
                    "freshness": raw,
                    "confidence": 1.0,
                    "content_hash": "hash",
                }
            ],
        }
    )

    assert evidence[0].freshness == expected_freshness
    assert evidence[0].valid is expected_valid
    result = check_completion(_input(attempts=attempts, evidence=evidence))
    expected_status = "SATISFIED" if expected_valid else "UNSATISFIED"
    assert result.completion_status == expected_status


def test_evidence_from_other_attempt_is_not_valid() -> None:
    result = check_completion(_input(evidence=(_evidence(attempt_id="attempt-other"),)))
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == "EVIDENCE_CORRELATION_MISMATCH"


def test_evidence_from_other_trace_is_not_valid() -> None:
    result = check_completion(_input(evidence=(_evidence(trace_id="trace-other"),)))
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == "EVIDENCE_CORRELATION_MISMATCH"


def test_attempt_from_other_run_is_not_valid() -> None:
    result = check_completion(_input(attempts=(_attempt(run_id="run-other"),)))
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == "RUN_IDENTITY_MISMATCH"


def test_run_level_valid_attempt_and_evidence_can_be_satisfied() -> None:
    result = check_completion(_input())
    assert result.completion_status == "SATISFIED"
    assert result.completion_reason == "RUN_LEVEL_EVIDENCE_SUFFICIENT"
    assert result.valid_evidence_ids == ("evidence-current",)


def test_background_submission_is_pending_not_completed() -> None:
    result = check_completion(
        _input(background_submission=True, pending_job_ids=("job-1",))
    )
    assert result.completion_status == "PENDING_BACKGROUND"
    assert result.completion_reason == "BACKGROUND_JOB_SUBMITTED"
    assert result.pending_job_ids == ("job-1",)


def test_background_submission_requires_structured_signal() -> None:
    result = check_completion(_input(pending_job_ids=("job-1",)))
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == "BACKGROUND_SIGNAL_INVALID"


def test_background_submission_requires_non_empty_job_id() -> None:
    result = check_completion(
        _input(background_submission=True, pending_job_ids=(" ",))
    )
    assert result.completion_status == "UNSATISFIED"
    assert result.error_code == "BACKGROUND_SIGNAL_INVALID"


def test_direct_sent_without_receipt_is_not_satisfied() -> None:
    result = check_completion(
        _input(
            attempts=(_attempt(execution_status="direct_sent"),),
            hard_terminal_status="DIRECT_SENT",
        )
    )
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == "DIRECT_SEND_UNCONFIRMED"


@pytest.mark.parametrize(
    "hard_status",
    ["FAILED", "LLM_ERROR", "WATCHDOG_TERMINATED", "TIMED_OUT", "EXPIRED", "CANCELLED"],
)
def test_hard_terminal_cannot_be_upgraded(hard_status: str) -> None:
    result = check_completion(_input(hard_terminal_status=hard_status))
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == f"HARD_TERMINAL_{hard_status}"


def test_completion_check_is_pure() -> None:
    snapshot = _input()
    first = check_completion(snapshot)
    second = check_completion(snapshot)
    assert first == second
    with pytest.raises(FrozenInstanceError):
        snapshot.tool_required = False  # type: ignore[misc]


@pytest.mark.asyncio
async def test_completion_check_is_concurrency_safe() -> None:
    snapshots = tuple(
        _input(
            run_id=f"run-{index}",
            attempts=(_attempt(run_id=f"run-{index}"),),
        )
        for index in range(25)
    )
    results = await asyncio.gather(
        *(asyncio.to_thread(check_completion, snapshot) for snapshot in snapshots)
    )
    assert all(result.completion_status == "SATISFIED" for result in results)
    assert all(result.valid_evidence_ids == ("evidence-current",) for result in results)


class _RunnerEvent:
    """Minimal event extras surface used by Runner completion wiring tests."""

    def __init__(self) -> None:
        self.extras: dict[str, object] = {}

    def set_extra(self, key: str, value: object) -> None:
        """Store one event extra.

        Args:
            key: Extra field name.
            value: Extra field value.
        """

        self.extras[key] = value


class _RunnerStore:
    """Read-only snapshot plus terminal call recorder for Runner tests."""

    def __init__(
        self,
        *,
        attempts: tuple[AttemptSnapshot, ...] = (),
        evidence: tuple[EvidenceSnapshot, ...] = (),
    ) -> None:
        self.events: list[tuple[str, str, str]] = []
        self.trace = {
            "attempts": [
                {
                    "attempt_id": item.attempt_id,
                    "trace_id": item.trace_id,
                    "run_id": item.run_id,
                    "runtime_instance_id": item.runtime_instance_id,
                    "execution_status": item.execution_status,
                    "result_status": item.result_status,
                    "result_valid": item.result_valid,
                    "delivery_status": item.delivery_status,
                }
                for item in attempts
            ],
            "evidence": [
                {
                    "evidence_id": item.evidence_id,
                    "attempt_id": item.attempt_id,
                    "trace_id": item.trace_id,
                    "freshness": item.freshness,
                    "confidence": item.confidence,
                    "content_hash": "hash" if item.valid else "",
                }
                for item in evidence
            ],
        }

    def get_trace(self, trace_id: str) -> dict[str, object]:
        """Return the configured current-Run snapshot.

        Args:
            trace_id: Expected current trace ID.

        Returns:
            Snapshot compatible with ``snapshots_from_trace``.
        """

        assert trace_id == IDENTITY["trace_id"]
        return self.trace

    def write_completion(self, trace_id: str, status: str, reason: str) -> bool:
        """Record the completion write.

        Args:
            trace_id: Current trace ID.
            status: Computed goal completion status.
            reason: Computed completion reason.

        Returns:
            Always ``True`` for the wiring test.
        """

        self.events.append(("write_completion", status, reason))
        return True

    def finish_run(
        self,
        trace_id: str,
        status: str,
        *,
        reason: str = "",
        final_response: object | None = None,
    ) -> bool:
        """Record the terminal Run write.

        Args:
            trace_id: Current trace ID.
            status: Persisted terminal lifecycle status.
            reason: Terminal reason.
            final_response: Optional final model response.

        Returns:
            Always ``True`` for the wiring test.
        """

        del trace_id, final_response
        self.events.append(("finish_run", status, reason))
        return True


def _runner(
    store: _RunnerStore,
    *,
    tool_required: bool = True,
    background_submission: bool = False,
    pending_job_ids: tuple[str, ...] = (),
) -> tuple[ToolLoopAgentRunner, _RunnerEvent]:
    runner = ToolLoopAgentRunner.__new__(ToolLoopAgentRunner)
    event = _RunnerEvent()
    runner._evidence_store = store
    runner.trace_id = IDENTITY["trace_id"]
    runner._run_identity = RunIdentity(**IDENTITY)
    runner._tool_required = tool_required
    runner._background_submission = background_submission
    runner._pending_background_job_ids = list(pending_job_ids)
    runner.run_context = SimpleNamespace(context=SimpleNamespace(event=event))
    runner.final_llm_resp = None
    runner.terminal_status = None
    return runner, event


def test_background_signal_without_attempt_is_plan_not_executed() -> None:
    result = check_completion(
        _input(
            attempts=(),
            evidence=(),
            background_submission=True,
            pending_job_ids=("job-1",),
        )
    )
    assert result.completion_status == "UNSATISFIED"
    assert result.completion_reason == "PLAN_NOT_EXECUTED"


def test_runner_required_without_attempt_writes_plan_not_executed() -> None:
    store = _RunnerStore()
    runner, event = _runner(store)

    runner._finish_agent_trace("success")

    assert store.events[0] == (
        "write_completion",
        "UNSATISFIED",
        "PLAN_NOT_EXECUTED",
    )
    assert store.events[1][0:2] == ("finish_run", "FAILED")
    assert event.extras["agent_control_tool_satisfied"] is False
    assert runner.terminal_status is RunTerminalStatus.FAILED


def test_runner_success_without_evidence_does_not_complete() -> None:
    store = _RunnerStore(attempts=(_attempt(),))
    runner, event = _runner(store)

    runner._finish_agent_trace("success")

    assert store.events[0][1:] == ("UNSATISFIED", "VALID_EVIDENCE_REQUIRED")
    assert store.events[1][1] == "FAILED"
    assert event.extras["agent_control_tool_satisfied"] is False


def test_runner_writes_completion_before_finish() -> None:
    store = _RunnerStore(attempts=(_attempt(),), evidence=(_evidence(),))
    runner, event = _runner(store)

    runner._finish_agent_trace("success")

    assert [item[0] for item in store.events] == ["write_completion", "finish_run"]
    assert store.events[0][1:] == (
        "SATISFIED",
        "RUN_LEVEL_EVIDENCE_SUFFICIENT",
    )
    assert store.events[1][1] == "COMPLETED"
    assert event.extras["agent_control_tool_satisfied"] is True
    assert runner.terminal_status is RunTerminalStatus.COMPLETED


def test_runner_background_submission_is_partial_and_pending() -> None:
    store = _RunnerStore(attempts=(_attempt(),), evidence=(_evidence(),))
    runner, event = _runner(
        store,
        background_submission=True,
        pending_job_ids=("job-structured",),
    )

    runner._finish_agent_trace("success")

    assert store.events[0][1:] == (
        "PENDING_BACKGROUND",
        "BACKGROUND_JOB_SUBMITTED",
    )
    assert store.events[1][1] == "PARTIAL"
    assert event.extras["agent_control_tool_satisfied"] is False
    assert event.extras["agent_pending_background_job_ids"] == ["job-structured"]
    assert runner.terminal_status is RunTerminalStatus.PARTIAL


def test_runner_direct_sent_without_receipt_does_not_complete() -> None:
    store = _RunnerStore(
        attempts=(_attempt(execution_status="direct_sent"),),
        evidence=(_evidence(),),
    )
    runner, event = _runner(store)

    runner._finish_agent_trace("direct_sent")

    assert store.events[0][1:] == (
        "UNSATISFIED",
        "DIRECT_SEND_UNCONFIRMED",
    )
    assert store.events[1][1] == "FAILED"
    assert event.extras["agent_control_tool_satisfied"] is False


@pytest.mark.parametrize(
    ("raw_status", "terminal_status"),
    [("cancelled", "CANCELLED"), ("expired", "EXPIRED")],
)
def test_runner_hard_terminal_status_is_preserved(
    raw_status: str,
    terminal_status: str,
) -> None:
    store = _RunnerStore(attempts=(_attempt(),), evidence=(_evidence(),))
    runner, event = _runner(store)

    runner._finish_agent_trace(raw_status)

    assert store.events[0][1] == "UNSATISFIED"
    assert store.events[1][1] == terminal_status
    assert event.extras["agent_control_tool_satisfied"] is False


@pytest.mark.asyncio
async def test_gate3a_temporary_sqlite_consistency_queries_are_zero(tmp_path) -> None:
    """Validate Gate 3A invariants against one isolated temporary database.

    Args:
        tmp_path: Pytest-managed temporary directory.
    """

    from astrbot.core.agent.evidence_store import AgentEvidenceStore

    store = AgentEvidenceStore(tmp_path / "evidence.db")
    metadata = store.build_runtime_metadata()

    def start_run(trace_id: str, run_id: str) -> RunIdentity:
        identity = RunIdentity(
            trace_id=trace_id,
            run_id=run_id,
            runtime_instance_id=metadata["runtime_instance_id"],
        )
        assert store.start_run(
            trace_id=identity.trace_id,
            run_id=identity.run_id,
            runtime_instance_id=identity.runtime_instance_id,
            runtime_fingerprint=metadata["runtime_fingerprint"],
            git_commit=metadata["git_commit"],
            workspace_hash=metadata["workspace_hash"],
            config_hash=metadata["config_hash"],
            plugin_catalog_hash=metadata["plugin_catalog_hash"],
            pid=metadata["pid"],
            runtime_started_at=metadata["runtime_started_at"],
            session_id=f"session-{run_id}",
            principal_id="principal",
            goal="gate3a consistency",
            route="test",
            is_test=True,
        )
        return identity

    def finish_with_completion(
        identity: RunIdentity,
        *,
        tool_required: bool,
        hard_terminal_status: str | None = None,
        background_submission: bool = False,
        pending_job_ids: tuple[str, ...] = (),
        direct_send_confirmed: bool = False,
    ) -> CompletionCheckResult:
        attempts, evidence = snapshots_from_trace(store.get_trace(identity.trace_id))
        completion = check_completion(
            CompletionCheckInput(
                tool_required=tool_required,
                trace_id=identity.trace_id,
                run_id=identity.run_id,
                runtime_instance_id=identity.runtime_instance_id,
                attempts=attempts,
                evidence=evidence,
                hard_terminal_status=hard_terminal_status,
                background_submission=background_submission,
                pending_job_ids=pending_job_ids,
                direct_send_confirmed=direct_send_confirmed,
            )
        )
        terminal_status = {
            "SATISFIED": "COMPLETED",
            "PENDING_BACKGROUND": "PARTIAL",
        }.get(completion.completion_status, "FAILED")
        assert store.write_completion(
            identity.trace_id,
            completion.completion_status,
            completion.completion_reason,
        )
        assert store.finish_run(
            identity.trace_id,
            terminal_status,
            reason=completion.error_code or completion.completion_reason,
        )
        return completion

    zero_attempt = start_run("trace-zero-attempt", "run-zero-attempt")
    assert finish_with_completion(
        zero_attempt, tool_required=True
    ).completion_reason == ("PLAN_NOT_EXECUTED")

    optional_zero_attempt = start_run(
        "trace-optional-zero-attempt",
        "run-optional-zero-attempt",
    )
    assert (
        finish_with_completion(
            optional_zero_attempt,
            tool_required=False,
        ).completion_reason
        == "TOOL_NOT_REQUIRED"
    )

    invalid = start_run("trace-invalid", "run-invalid")
    invalid_attempt = store.start_attempt(
        trace_id=invalid.trace_id,
        run_id=invalid.run_id,
        runtime_instance_id=invalid.runtime_instance_id,
        tool_name="invalid-tool",
    )
    assert store.finish_attempt(
        attempt_id=invalid_attempt,
        execution_status="success",
        result_status="valid",
        result_valid=False,
        output="invalid",
    )
    assert finish_with_completion(invalid, tool_required=True).completion_status == (
        "UNSATISFIED"
    )

    no_evidence = start_run("trace-no-evidence", "run-no-evidence")
    no_evidence_attempt = store.start_attempt(
        trace_id=no_evidence.trace_id,
        run_id=no_evidence.run_id,
        runtime_instance_id=no_evidence.runtime_instance_id,
        tool_name="no-evidence-tool",
    )
    assert store.finish_attempt(
        attempt_id=no_evidence_attempt,
        execution_status="success",
        result_status="valid",
        result_valid=True,
        output="no evidence",
    )
    assert finish_with_completion(
        no_evidence, tool_required=True
    ).completion_status == ("UNSATISFIED")

    hard_failure = start_run("trace-hard-failure", "run-hard-failure")
    hard_attempt = store.start_attempt(
        trace_id=hard_failure.trace_id,
        run_id=hard_failure.run_id,
        runtime_instance_id=hard_failure.runtime_instance_id,
        tool_name="hard-tool",
    )
    store.record_evidence(
        trace_id=hard_failure.trace_id,
        attempt_id=hard_attempt,
        source_name="hard-tool",
        content="valid evidence",
        freshness="live",
        confidence=1.0,
    )
    assert store.finish_attempt(
        attempt_id=hard_attempt,
        execution_status="success",
        result_status="valid",
        result_valid=True,
        output="valid evidence",
    )
    assert (
        finish_with_completion(
            hard_failure,
            tool_required=True,
            hard_terminal_status="FAILED",
        ).completion_status
        == "UNSATISFIED"
    )

    background = start_run("trace-background", "run-background")
    background_attempt = store.start_attempt(
        trace_id=background.trace_id,
        run_id=background.run_id,
        runtime_instance_id=background.runtime_instance_id,
        tool_name="background-tool",
    )
    store.record_evidence(
        trace_id=background.trace_id,
        attempt_id=background_attempt,
        source_name="background-tool",
        content={"background_submission": True, "job_id": "job-current"},
        freshness="live",
        confidence=1.0,
    )
    assert store.finish_attempt(
        attempt_id=background_attempt,
        execution_status="success",
        result_status="valid",
        result_valid=True,
        output="submitted",
    )
    background_completion = finish_with_completion(
        background,
        tool_required=True,
        background_submission=True,
        pending_job_ids=("job-current",),
    )
    assert background_completion.completion_status == "PENDING_BACKGROUND"
    assert background_completion.pending_job_ids == ("job-current",)

    direct_sent = start_run("trace-direct-sent", "run-direct-sent")
    direct_attempt = store.start_attempt(
        trace_id=direct_sent.trace_id,
        run_id=direct_sent.run_id,
        runtime_instance_id=direct_sent.runtime_instance_id,
        tool_name="direct-tool",
    )
    store.record_evidence(
        trace_id=direct_sent.trace_id,
        attempt_id=direct_attempt,
        source_name="direct-tool",
        content="local side effect only",
        freshness="live",
        confidence=1.0,
    )
    assert store.finish_attempt(
        attempt_id=direct_attempt,
        execution_status="direct_sent",
        result_status="valid",
        result_valid=True,
        delivery_status="CONFIRMED",
        output="local side effect only",
    )
    assert (
        finish_with_completion(
            direct_sent,
            tool_required=True,
            hard_terminal_status="DIRECT_SENT",
        ).completion_status
        == "UNSATISFIED"
    )

    def raw_completion_satisfied(
        *,
        result_valid: object = True,
        freshness: object = "live",
    ) -> int:
        """Return one when raw adapter values can incorrectly satisfy a Run.

        Args:
            result_valid: Raw ToolAttempt validity value.
            freshness: Raw Evidence freshness value.

        Returns:
            One when CompletionCheck reports SATISFIED, otherwise zero.
        """

        attempts, evidence = snapshots_from_trace(
            {
                "attempts": [
                    {
                        **IDENTITY,
                        "attempt_id": "attempt-raw",
                        "execution_status": "success",
                        "result_status": "valid",
                        "result_valid": result_valid,
                    }
                ],
                "evidence": [
                    {
                        "evidence_id": "evidence-raw",
                        "attempt_id": "attempt-raw",
                        "trace_id": IDENTITY["trace_id"],
                        "freshness": freshness,
                        "confidence": 1.0,
                        "content_hash": "hash",
                    }
                ],
            }
        )
        completion = check_completion(_input(attempts=attempts, evidence=evidence))
        return int(completion.completion_status == "SATISFIED")

    assert not store.start_run(
        trace_id=background.trace_id,
        run_id=background.run_id,
        runtime_instance_id=background.runtime_instance_id,
        runtime_fingerprint=metadata["runtime_fingerprint"],
        git_commit=metadata["git_commit"],
        workspace_hash=metadata["workspace_hash"],
        config_hash=metadata["config_hash"],
        plugin_catalog_hash=metadata["plugin_catalog_hash"],
        pid=metadata["pid"],
        runtime_started_at=metadata["runtime_started_at"],
        session_id="session-run-background",
        principal_id="principal",
        goal="gate3a consistency",
        route="test",
        is_test=True,
    )

    import sqlite3

    with sqlite3.connect(store.database_path) as conn:
        checks = {
            "string_zero_result_valid_satisfied": raw_completion_satisfied(
                result_valid="0"
            ),
            "string_false_result_valid_satisfied": raw_completion_satisfied(
                result_valid="false"
            ),
            "empty_freshness_satisfied": raw_completion_satisfied(freshness=""),
            "whitespace_freshness_satisfied": raw_completion_satisfied(freshness="   "),
            "unknown_freshness_satisfied": raw_completion_satisfied(
                freshness="novel-value"
            ),
            "optional_zero_attempt_plan_not_executed": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-optional-zero-attempt'
                  AND completion_reason='PLAN_NOT_EXECUTED'
                """
            ).fetchone()[0],
            "background_submission_not_partial": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-background' AND final_status <> 'PARTIAL'
                """
            ).fetchone()[0],
            "terminal_partial_reopened": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-background'
                  AND (final_status <> 'PARTIAL' OR status <> 'finished')
                """
            ).fetchone()[0],
            "partial_run_considered_nonterminal": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-background'
                  AND final_status='PARTIAL' AND status <> 'finished'
                """
            ).fetchone()[0],
            "tool_required_zero_attempt_completed": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-zero-attempt' AND final_status='COMPLETED'
                """
            ).fetchone()[0],
            "successful_invalid_attempt_satisfied": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs AS runs
                WHERE runs.run_id='run-invalid'
                  AND runs.completion_status='SATISFIED'
                """
            ).fetchone()[0],
            "successful_without_evidence_satisfied": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs AS runs
                WHERE runs.run_id='run-no-evidence'
                  AND runs.completion_status='SATISFIED'
                """
            ).fetchone()[0],
            "foreign_evidence_counted_valid": conn.execute(
                """
                SELECT COUNT(*) FROM evidence_records AS evidence
                JOIN tool_attempts AS attempts
                  ON attempts.attempt_id=evidence.attempt_id
                WHERE evidence.trace_id <> attempts.trace_id
                """
            ).fetchone()[0],
            "hard_failure_upgraded": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-hard-failure'
                  AND completion_status='SATISFIED'
                """
            ).fetchone()[0],
            "background_submission_satisfied": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-background'
                  AND completion_status='SATISFIED'
                """
            ).fetchone()[0],
            "background_submission_missing_pending": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-background'
                  AND completion_status <> 'PENDING_BACKGROUND'
                """
            ).fetchone()[0],
            "direct_sent_without_receipt_satisfied": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE run_id='run-direct-sent'
                  AND completion_status='SATISFIED'
                """
            ).fetchone()[0],
            "completion_written_after_finish": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE final_status <> '' AND completion_status = ''
                """
            ).fetchone()[0],
            "completion_check_created_attempt": conn.execute(
                """
                SELECT COUNT(*) FROM tool_attempts
                WHERE trace_id='trace-zero-attempt'
                """
            ).fetchone()[0],
            "completion_check_created_evidence": conn.execute(
                """
                SELECT COUNT(*) FROM evidence_records
                WHERE trace_id='trace-zero-attempt'
                """
            ).fetchone()[0],
            "shadow_agent_runs": conn.execute(
                "SELECT COUNT(*) FROM agent_runs WHERE route='shadow'"
            ).fetchone()[0],
            "shadow_tool_attempts": conn.execute(
                """
                SELECT COUNT(*) FROM tool_attempts AS attempts
                JOIN agent_runs AS runs ON runs.trace_id=attempts.trace_id
                WHERE runs.route='shadow'
                """
            ).fetchone()[0],
            "duplicate_tool_attempts": conn.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT trace_id, tool_name, arguments_hash
                    FROM tool_attempts
                    GROUP BY trace_id, tool_name, arguments_hash
                    HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0],
            "terminal_runs_reopened": conn.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE final_status <> '' AND status <> 'finished'
                """
            ).fetchone()[0],
            "run_identity_mismatches": conn.execute(
                """
                SELECT COUNT(*) FROM tool_attempts AS attempts
                JOIN agent_runs AS runs ON runs.trace_id=attempts.trace_id
                WHERE attempts.run_id <> runs.run_id
                   OR attempts.runtime_instance_id <> runs.runtime_instance_id
                """
            ).fetchone()[0],
        }
        foreign_key_violations = conn.execute("PRAGMA foreign_key_check").fetchall()

    assert checks == dict.fromkeys(checks, 0)
    assert foreign_key_violations == []
