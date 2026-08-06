"""Gate 2A tests for canonical AgentRun and ToolAttempt writers."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from astrbot.core.agent.evidence_store import AgentEvidenceStore


def _start_run(
    store: AgentEvidenceStore,
    *,
    trace_id: str = "trace-1",
    run_id: str = "run-1",
    runtime_instance_id: str = "runtime-1",
) -> None:
    """Create one live run for writer tests.

    Args:
        store: Temporary evidence store under test.
        trace_id: Trace identifier.
        run_id: Run identifier.
        runtime_instance_id: Runtime instance identifier.
    """

    assert store.start_run(
        trace_id=trace_id,
        session_id="session-1",
        principal_id="user-1",
        goal="test goal",
        runtime_instance_id=runtime_instance_id,
        run_id=run_id,
        route="standard",
        is_test=True,
    )


def _start_attempt(
    store: AgentEvidenceStore,
    *,
    trace_id: str = "trace-1",
    run_id: str = "run-1",
    runtime_instance_id: str = "runtime-1",
    tool_name: str = "read_data",
) -> str:
    """Create one live attempt for writer tests.

    Args:
        store: Temporary evidence store under test.
        trace_id: Parent trace identifier.
        run_id: Parent run identifier.
        runtime_instance_id: Parent runtime instance identifier.
        tool_name: Tool name.

    Returns:
        Created attempt identifier.
    """

    return store.start_attempt(
        trace_id=trace_id,
        run_id=run_id,
        runtime_instance_id=runtime_instance_id,
        tool_name=tool_name,
        arguments={"query": "value"},
    )


def test_start_run_is_idempotent_without_reopening_terminal_run(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    first = store.get_trace("trace-1")["run"]

    assert (
        store.start_run(
            trace_id="trace-1",
            session_id="changed-session",
            principal_id="changed-user",
            goal="changed goal",
            runtime_instance_id="runtime-1",
            run_id="run-1",
            route="deep",
        )
        is False
    )
    retried = store.get_trace("trace-1")["run"]
    assert retried["started_at"] == first["started_at"]
    assert store.write_completion("trace-1", "SATISFIED", "done") is True
    assert store.finish_run("trace-1", "success") is True

    assert (
        store.start_run(
            trace_id="trace-1",
            session_id="changed-session",
            principal_id="changed-user",
            goal="changed goal",
            runtime_instance_id="runtime-1",
            run_id="run-1",
            route="deep",
        )
        is False
    )
    terminal = store.get_trace("trace-1")["run"]
    assert terminal["final_status"] == "COMPLETED"
    assert terminal["completion_status"] == "SATISFIED"
    assert terminal["started_at"] == first["started_at"]


@pytest.mark.parametrize(
    ("run_id", "runtime_instance_id"),
    [("other-run", "runtime-1"), ("run-1", "other-runtime")],
)
def test_start_run_rejects_trace_association_conflicts(
    tmp_path, run_id: str, runtime_instance_id: str
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)

    with pytest.raises(ValueError, match="association conflict"):
        store.start_run(
            trace_id="trace-1",
            session_id="session-1",
            principal_id="user-1",
            goal="test goal",
            runtime_instance_id=runtime_instance_id,
            run_id=run_id,
            route="standard",
        )


def test_concurrent_finish_run_only_one_writer_wins(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    first_store = AgentEvidenceStore(db_path)
    second_store = AgentEvidenceStore(db_path)
    _start_run(first_store)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: item[0].finish_run("trace-1", item[1]),
                [(first_store, "success"), (second_store, "failed")],
            )
        )

    assert sorted(results) == [False, True]
    assert first_store.get_trace("trace-1")["run"]["final_status"] in {
        "COMPLETED",
        "FAILED",
    }


def test_cancel_run_does_not_overwrite_completed_run(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)

    assert store.finish_run("trace-1", "success") is True
    assert store.cancel_run("trace-1", "USER_CANCELLED") is False
    assert store.get_trace("trace-1")["run"]["final_status"] == "COMPLETED"


def test_finish_and_cancel_compare_and_set(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    first_store = AgentEvidenceStore(db_path)
    second_store = AgentEvidenceStore(db_path)
    _start_run(first_store)

    with ThreadPoolExecutor(max_workers=2) as pool:
        finish = pool.submit(first_store.finish_run, "trace-1", "success")
        cancel = pool.submit(second_store.cancel_run, "trace-1", "USER_CANCELLED")
        results = [finish.result(), cancel.result()]

    assert sorted(results) == [False, True]


def test_confirmed_send_requires_ids_and_is_monotonic(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    assert store.finish_run("trace-1", "success") is True

    with pytest.raises(ValueError, match="requires platform_message_ids"):
        store.write_send("trace-1", "CONFIRMED")

    assert store.write_send("trace-1", "CONFIRMED", "message-1") is True
    assert store.write_send("trace-1", "CONFIRMED", "message-1") is False
    assert store.write_send("trace-1", "FAILED", "") is False
    with pytest.raises(ValueError, match="cannot be overwritten"):
        store.write_send("trace-1", "CONFIRMED", "message-2")

    run = store.get_trace("trace-1")["run"]
    assert run["send_status"] == "CONFIRMED"
    assert run["platform_message_ids"] == "message-1"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("run_id", "   ", "run_id must be non-empty"),
        (
            "runtime_instance_id",
            "   ",
            "runtime_instance_id must be non-empty",
        ),
    ],
)
def test_start_attempt_rejects_empty_parent_identity(
    tmp_path, field: str, value: str, message: str
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    kwargs = {
        "trace_id": "trace-1",
        "run_id": "run-1",
        "runtime_instance_id": "runtime-1",
        "tool_name": "read_data",
    }
    kwargs[field] = value

    with pytest.raises(ValueError, match=message):
        store.start_attempt(**kwargs)


def test_start_attempt_rejects_missing_parent_run(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")

    with pytest.raises(ValueError, match="no matching non-terminal parent run"):
        _start_attempt(store)


@pytest.mark.parametrize(
    ("trace_id", "run_id", "runtime_instance_id"),
    [
        ("other-trace", "run-1", "runtime-1"),
        ("trace-1", "other-run", "runtime-1"),
        ("trace-1", "run-1", "other-runtime"),
    ],
)
def test_start_attempt_rejects_parent_identity_mismatch(
    tmp_path, trace_id: str, run_id: str, runtime_instance_id: str
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)

    with pytest.raises(ValueError, match="no matching non-terminal parent run"):
        _start_attempt(
            store,
            trace_id=trace_id,
            run_id=run_id,
            runtime_instance_id=runtime_instance_id,
        )


def test_start_attempt_rejects_terminal_parent_run(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    assert store.finish_run("trace-1", "success") is True

    with pytest.raises(ValueError, match="no matching non-terminal parent run"):
        _start_attempt(store)


def test_start_attempt_initial_state_is_explicit(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)
    attempt = store.get_trace("trace-1")["attempts"][0]

    assert attempt["attempt_id"] == attempt_id
    assert attempt["status"] == "running"
    assert attempt["execution_status"] == ""
    assert attempt["result_status"] == ""
    assert attempt["result_valid"] == 0
    assert attempt["finished_at"] is None


def test_finish_attempt_is_idempotent(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)

    assert (
        store.finish_attempt(
            attempt_id=attempt_id,
            execution_status="failed",
            result_status="invalid",
            result_valid=False,
            error_code="first",
        )
        is True
    )
    assert (
        store.finish_attempt(
            attempt_id=attempt_id,
            execution_status="success",
            result_status="valid",
            result_valid=True,
            error_code="second",
        )
        is False
    )
    attempt = store.get_trace("trace-1")["attempts"][0]
    assert attempt["execution_status"] == "failed"
    assert attempt["error_code"] == "first"
    assert attempt["result_valid"] == 0


def test_concurrent_finish_attempt_only_one_writer_wins(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    first_store = AgentEvidenceStore(db_path)
    second_store = AgentEvidenceStore(db_path)
    _start_run(first_store)
    attempt_id = _start_attempt(first_store)

    def finish(store: AgentEvidenceStore, error_code: str) -> bool:
        return store.finish_attempt(
            attempt_id=attempt_id,
            execution_status="failed",
            result_status="invalid",
            result_valid=False,
            error_code=error_code,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: finish(*item),
                [(first_store, "first"), (second_store, "second")],
            )
        )

    assert sorted(results) == [False, True]
    attempt = first_store.get_trace("trace-1")["attempts"][0]
    assert attempt["error_code"] in {"first", "second"}


@pytest.mark.parametrize(
    ("execution_status", "result_status"),
    [
        ("failed", "valid"),
        ("timeout", "valid"),
        ("timed_out", "valid"),
        ("cancelled", "valid"),
        ("success", "empty"),
        ("success", "invalid"),
        ("success", "unavailable"),
        ("success", "stale"),
        ("success", "unknown"),
        ("success", "unverified"),
    ],
)
def test_finish_attempt_forces_invalid_statuses_false(
    tmp_path, execution_status: str, result_status: str
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)
    store.record_evidence(
        trace_id="trace-1",
        attempt_id=attempt_id,
        source_name="read_data",
        content="usable result",
        freshness="live",
        confidence=1.0,
    )

    assert store.finish_attempt(
        attempt_id=attempt_id,
        execution_status=execution_status,
        result_status=result_status,
        result_valid=True,
    )
    assert store.get_trace("trace-1")["attempts"][0]["result_valid"] == 0


def test_success_without_valid_evidence_is_false(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)

    assert store.finish_attempt(
        attempt_id=attempt_id,
        execution_status="success",
        result_status="valid",
        result_valid=True,
    )
    assert store.get_trace("trace-1")["attempts"][0]["result_valid"] == 0


def test_success_requires_valid_evidence_for_same_attempt_and_trace(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    valid_attempt_id = _start_attempt(store, tool_name="valid_tool")
    other_attempt_id = _start_attempt(store, tool_name="other_tool")
    store.record_evidence(
        trace_id="trace-1",
        attempt_id=valid_attempt_id,
        source_name="valid_tool",
        content="usable result",
        freshness="live",
        confidence=1.0,
    )

    assert store.finish_attempt(
        attempt_id=other_attempt_id,
        execution_status="success",
        result_status="valid",
        result_valid=True,
    )
    assert store.finish_attempt(
        attempt_id=valid_attempt_id,
        execution_status="success",
        result_status="valid",
        result_valid=True,
    )
    attempts = {
        item["attempt_id"]: item for item in store.get_trace("trace-1")["attempts"]
    }
    assert attempts[other_attempt_id]["result_valid"] == 0
    assert attempts[valid_attempt_id]["result_valid"] == 1


def test_finish_attempt_rejects_none_result_valid(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)

    with pytest.raises(ValueError, match="explicitly true or false"):
        store.finish_attempt(
            attempt_id=attempt_id,
            execution_status="success",
            result_status="valid",
            result_valid=None,
        )


def test_compatibility_attempt_writers_delegate_to_canonical_methods(
    tmp_path, monkeypatch
) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    calls: list[tuple[str, dict]] = []

    def start_proxy(**kwargs):
        calls.append(("start", kwargs))
        return "attempt-id"

    def finish_proxy(**kwargs):
        calls.append(("finish", kwargs))
        return True

    monkeypatch.setattr(store, "start_attempt", start_proxy)
    monkeypatch.setattr(store, "finish_attempt", finish_proxy)

    assert (
        store.start_attempt_v2(
            trace_id="trace-1",
            run_id="run-1",
            runtime_instance_id="runtime-1",
            tool_name="read_data",
        )
        == "attempt-id"
    )
    assert store.finish_attempt_v2(
        "attempt-id",
        execution_status="failed",
        result_status="invalid",
        result_valid=False,
    )
    assert [call[0] for call in calls] == ["start", "finish"]


def test_tmp_database_consistency_queries_are_zero(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")
    _start_run(store)
    attempt_id = _start_attempt(store)
    store.record_evidence(
        trace_id="trace-1",
        attempt_id=attempt_id,
        source_name="read_data",
        content="usable result",
        freshness="live",
        confidence=1.0,
    )
    store.finish_attempt(
        attempt_id=attempt_id,
        execution_status="success",
        result_status="valid",
        result_valid=True,
    )
    store.finish_run("trace-1", "success")

    with sqlite3.connect(tmp_path / "evidence.db") as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        checks = {
            "foreign_keys": len(conn.execute("PRAGMA foreign_key_check").fetchall()),
            "orphan_attempts": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts AS attempt
                LEFT JOIN agent_runs AS run ON run.trace_id = attempt.trace_id
                WHERE run.trace_id IS NULL
                """
            ).fetchone()[0],
            "identity_mismatches": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts AS attempt
                JOIN agent_runs AS run ON run.trace_id = attempt.trace_id
                WHERE attempt.run_id <> run.run_id
                   OR attempt.runtime_instance_id <> run.runtime_instance_id
                """
            ).fetchone()[0],
            "orphan_evidence": conn.execute(
                """
                SELECT COUNT(*)
                FROM evidence_records AS evidence
                LEFT JOIN tool_attempts AS attempt
                    ON attempt.attempt_id = evidence.attempt_id
                   AND attempt.trace_id = evidence.trace_id
                WHERE attempt.attempt_id IS NULL
                """
            ).fetchone()[0],
            "invalid_running_attempts": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts
                WHERE status = 'running' AND finished_at IS NOT NULL
                """
            ).fetchone()[0],
            "invalid_terminal_attempts": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts
                WHERE status <> 'running' AND finished_at IS NULL
                """
            ).fetchone()[0],
            "forced_false_violations": conn.execute(
                """
                SELECT COUNT(*)
                FROM tool_attempts
                WHERE result_valid = 1
                  AND (
                    LOWER(execution_status) IN (
                        'failed', 'timeout', 'timed_out', 'cancelled'
                    )
                    OR LOWER(result_status) IN (
                        'empty', 'invalid', 'unavailable', 'stale',
                        'unknown', 'unverified'
                    )
                  )
                """
            ).fetchone()[0],
        }

    assert checks == dict.fromkeys(checks, 0)
