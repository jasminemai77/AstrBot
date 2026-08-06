from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import uuid4

from astrbot.core.utils.astrbot_path import get_astrbot_data_path

logger = logging.getLogger(__name__)


class AgentEvidenceStore:
    """Persist bounded, redacted Agent execution traces and evidence metadata."""

    TERMINAL_STATUSES = frozenset(
        {
            "COMPLETED",
            "DEGRADED",
            "PARTIAL",
            "FAILED",
            "CANCELLED",
            "REJECTED",
            "EXPIRED",
            "INTERRUPTED",
        }
    )

    def __init__(self, database_path: Path | None = None) -> None:
        """Initialize the trace database.

        Args:
            database_path: Optional SQLite path, primarily used by tests.
        """

        self.database_path = database_path or (
            Path(get_astrbot_data_path()) / "agent_evidence.db"
        )
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()
        # A newly-created store represents a fresh process lifecycle. Any
        # previous non-terminal runs are therefore no longer executable.
        self.mark_inflight_interrupted()

    def _connect(self):
        """Open a SQLite connection with foreign-key enforcement enabled.

        Returns:
            A closing context manager wrapping the configured SQLite connection.
        """

        conn = sqlite3.connect(self.database_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return closing(conn)

    def _initialize(self) -> None:
        """Create the fresh schema and safely converge legacy databases."""

        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_runs (
                    trace_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    runtime_instance_id TEXT NOT NULL DEFAULT '',
                    run_id TEXT NOT NULL DEFAULT '',
                    parent_trace_id TEXT NOT NULL DEFAULT '',
                    runtime_fingerprint TEXT NOT NULL DEFAULT '',
                    git_commit TEXT NOT NULL DEFAULT '',
                    workspace_hash TEXT NOT NULL DEFAULT '',
                    config_hash TEXT NOT NULL DEFAULT '',
                    plugin_catalog_hash TEXT NOT NULL DEFAULT '',
                    pid INTEGER NOT NULL DEFAULT 0,
                    runtime_started_at REAL NOT NULL DEFAULT 0,
                    is_test INTEGER NOT NULL DEFAULT 0,
                    status_schema_version INTEGER NOT NULL DEFAULT 1,
                    principal_id TEXT NOT NULL,
                    goal_hash TEXT NOT NULL,
                    route TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    final_status TEXT NOT NULL DEFAULT '',
                    raw_final_status TEXT NOT NULL DEFAULT '',
                    run_phase TEXT NOT NULL DEFAULT 'RECEIVED',
                    completion_status TEXT NOT NULL DEFAULT '',
                    completion_reason TEXT NOT NULL DEFAULT '',
                    reply_text_hash TEXT NOT NULL DEFAULT '',
                    reply_length INTEGER NOT NULL DEFAULT 0,
                    send_status TEXT NOT NULL DEFAULT '',
                    platform_message_ids TEXT NOT NULL DEFAULT '',
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    last_activity_at REAL,
                    deadline_at REAL,
                    plan_json TEXT NOT NULL DEFAULT '',
                    current_step INTEGER NOT NULL DEFAULT 0,
                    checkpoint_json TEXT NOT NULL DEFAULT '',
                    terminal_reason TEXT NOT NULL DEFAULT '',
                    recovery_count INTEGER NOT NULL DEFAULT 0,
                    final_response_hash TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS tool_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    run_id TEXT NOT NULL DEFAULT '',
                    runtime_instance_id TEXT NOT NULL DEFAULT '',
                    tool_name TEXT NOT NULL,
                    tool_version TEXT NOT NULL DEFAULT '',
                    capability_id TEXT NOT NULL DEFAULT '',
                    plugin_id TEXT NOT NULL DEFAULT '',
                    arguments_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    execution_status TEXT NOT NULL DEFAULT '',
                    result_status TEXT NOT NULL DEFAULT '',
                    delivery_status TEXT NOT NULL DEFAULT '',
                    result_valid INTEGER NOT NULL DEFAULT 0,
                    error_code TEXT NOT NULL DEFAULT '',
                    cancel_reason TEXT NOT NULL DEFAULT '',
                    output_hash TEXT NOT NULL DEFAULT '',
                    queue_wait_ms INTEGER NOT NULL DEFAULT 0,
                    lease_wait_ms INTEGER NOT NULL DEFAULT 0,
                    execution_ms INTEGER NOT NULL DEFAULT 0,
                    delivery_ms INTEGER NOT NULL DEFAULT 0,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    FOREIGN KEY(trace_id) REFERENCES agent_runs(trace_id)
                );
                CREATE TABLE IF NOT EXISTS evidence_records (
                    evidence_id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    attempt_id TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    source_url TEXT NOT NULL DEFAULT '',
                    captured_at REAL NOT NULL,
                    freshness TEXT NOT NULL DEFAULT 'unknown',
                    confidence REAL NOT NULL DEFAULT 0,
                    content_hash TEXT NOT NULL,
                    FOREIGN KEY(trace_id) REFERENCES agent_runs(trace_id),
                    FOREIGN KEY(attempt_id) REFERENCES tool_attempts(attempt_id)
                );
                CREATE TABLE IF NOT EXISTS processed_events (
                    event_fingerprint TEXT PRIMARY KEY,
                    platform_message_id TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    first_seen_at REAL NOT NULL,
                    owner_runtime_instance_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PROCESSING'
                );
                CREATE TABLE IF NOT EXISTS response_bundles (
                    event_correlation_id TEXT PRIMARY KEY,
                    bundle_id TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )

            migrations = {
                "agent_runs": {
                    "session_id": "TEXT NOT NULL DEFAULT ''",
                    "runtime_instance_id": "TEXT NOT NULL DEFAULT ''",
                    "run_id": "TEXT NOT NULL DEFAULT ''",
                    "parent_trace_id": "TEXT NOT NULL DEFAULT ''",
                    "runtime_fingerprint": "TEXT NOT NULL DEFAULT ''",
                    "git_commit": "TEXT NOT NULL DEFAULT ''",
                    "workspace_hash": "TEXT NOT NULL DEFAULT ''",
                    "config_hash": "TEXT NOT NULL DEFAULT ''",
                    "plugin_catalog_hash": "TEXT NOT NULL DEFAULT ''",
                    "pid": "INTEGER NOT NULL DEFAULT 0",
                    "runtime_started_at": "REAL NOT NULL DEFAULT 0",
                    "is_test": "INTEGER NOT NULL DEFAULT 0",
                    "status_schema_version": "INTEGER NOT NULL DEFAULT 1",
                    "principal_id": "TEXT NOT NULL DEFAULT ''",
                    "goal_hash": "TEXT NOT NULL DEFAULT ''",
                    "route": "TEXT NOT NULL DEFAULT ''",
                    "status": "TEXT NOT NULL DEFAULT ''",
                    "started_at": "REAL NOT NULL DEFAULT 0",
                    "finished_at": "REAL",
                    "final_status": "TEXT NOT NULL DEFAULT ''",
                    "raw_final_status": "TEXT NOT NULL DEFAULT ''",
                    "run_phase": "TEXT NOT NULL DEFAULT 'RECEIVED'",
                    "completion_status": "TEXT NOT NULL DEFAULT ''",
                    "completion_reason": "TEXT NOT NULL DEFAULT ''",
                    "reply_text_hash": "TEXT NOT NULL DEFAULT ''",
                    "reply_length": "INTEGER NOT NULL DEFAULT 0",
                    "send_status": "TEXT NOT NULL DEFAULT ''",
                    "platform_message_ids": "TEXT NOT NULL DEFAULT ''",
                    "cancel_reason": "TEXT NOT NULL DEFAULT ''",
                    "last_activity_at": "REAL",
                    "deadline_at": "REAL",
                    "plan_json": "TEXT NOT NULL DEFAULT ''",
                    "current_step": "INTEGER NOT NULL DEFAULT 0",
                    "checkpoint_json": "TEXT NOT NULL DEFAULT ''",
                    "terminal_reason": "TEXT NOT NULL DEFAULT ''",
                    "recovery_count": "INTEGER NOT NULL DEFAULT 0",
                    "final_response_hash": "TEXT NOT NULL DEFAULT ''",
                },
                "tool_attempts": {
                    "trace_id": "TEXT NOT NULL DEFAULT ''",
                    "run_id": "TEXT NOT NULL DEFAULT ''",
                    "runtime_instance_id": "TEXT NOT NULL DEFAULT ''",
                    "tool_name": "TEXT NOT NULL DEFAULT ''",
                    "tool_version": "TEXT NOT NULL DEFAULT ''",
                    "capability_id": "TEXT NOT NULL DEFAULT ''",
                    "plugin_id": "TEXT NOT NULL DEFAULT ''",
                    "arguments_hash": "TEXT NOT NULL DEFAULT ''",
                    "status": "TEXT NOT NULL DEFAULT ''",
                    "execution_status": "TEXT NOT NULL DEFAULT ''",
                    "result_status": "TEXT NOT NULL DEFAULT ''",
                    "delivery_status": "TEXT NOT NULL DEFAULT ''",
                    "result_valid": "INTEGER NOT NULL DEFAULT 0",
                    "error_code": "TEXT NOT NULL DEFAULT ''",
                    "cancel_reason": "TEXT NOT NULL DEFAULT ''",
                    "output_hash": "TEXT NOT NULL DEFAULT ''",
                    "queue_wait_ms": "INTEGER NOT NULL DEFAULT 0",
                    "lease_wait_ms": "INTEGER NOT NULL DEFAULT 0",
                    "execution_ms": "INTEGER NOT NULL DEFAULT 0",
                    "delivery_ms": "INTEGER NOT NULL DEFAULT 0",
                    "started_at": "REAL NOT NULL DEFAULT 0",
                    "finished_at": "REAL",
                },
                "evidence_records": {
                    "trace_id": "TEXT NOT NULL DEFAULT ''",
                    "attempt_id": "TEXT NOT NULL DEFAULT ''",
                    "source_type": "TEXT NOT NULL DEFAULT ''",
                    "source_name": "TEXT NOT NULL DEFAULT ''",
                    "source_url": "TEXT NOT NULL DEFAULT ''",
                    "captured_at": "REAL NOT NULL DEFAULT 0",
                    "freshness": "TEXT NOT NULL DEFAULT 'unknown'",
                    "confidence": "REAL NOT NULL DEFAULT 0",
                    "content_hash": "TEXT NOT NULL DEFAULT ''",
                },
                "processed_events": {
                    "platform_message_id": "TEXT NOT NULL DEFAULT ''",
                    "session_id": "TEXT NOT NULL DEFAULT ''",
                    "first_seen_at": "REAL NOT NULL DEFAULT 0",
                    "owner_runtime_instance_id": "TEXT NOT NULL DEFAULT ''",
                    "status": "TEXT NOT NULL DEFAULT 'PROCESSING'",
                },
                "response_bundles": {
                    "bundle_id": "TEXT NOT NULL DEFAULT ''",
                    "trace_id": "TEXT NOT NULL DEFAULT ''",
                    "run_id": "TEXT NOT NULL DEFAULT ''",
                    "created_at": "REAL NOT NULL DEFAULT 0",
                },
            }
            for table_name, table_migrations in migrations.items():
                columns = {
                    row[1]
                    for row in conn.execute(
                        f"PRAGMA table_info({table_name})"
                    ).fetchall()
                }
                for name, declaration in table_migrations.items():
                    if name not in columns:
                        conn.execute(
                            f"ALTER TABLE {table_name} ADD COLUMN {name} {declaration}"
                        )

            conn.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_agent_runs_identity
                    ON agent_runs(trace_id, run_id, runtime_instance_id);
                CREATE INDEX IF NOT EXISTS idx_tool_attempts_trace
                    ON tool_attempts(trace_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_tool_attempts_identity
                    ON tool_attempts(trace_id, run_id, runtime_instance_id);
                CREATE INDEX IF NOT EXISTS idx_evidence_trace
                    ON evidence_records(trace_id, captured_at);
                CREATE INDEX IF NOT EXISTS idx_evidence_attempt
                    ON evidence_records(attempt_id, trace_id);
                CREATE INDEX IF NOT EXISTS idx_processed_events_message
                    ON processed_events(platform_message_id, session_id);
                CREATE INDEX IF NOT EXISTS idx_response_bundles_trace
                    ON response_bundles(trace_id, run_id);
                """
            )
            conn.commit()
            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                logger.warning(
                    "Agent evidence database contains %d historical foreign-key "
                    "violation(s); no rows were modified.",
                    len(violations),
                )

    @staticmethod
    def _hash(value: Any) -> str:
        if isinstance(value, str):
            raw = value.encode("utf-8", errors="replace")
        else:
            raw = json.dumps(
                value, ensure_ascii=False, sort_keys=True, default=str
            ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @staticmethod
    def build_runtime_fingerprint() -> str:
        """Build a compact runtime fingerprint for stale detection."""
        version = ""
        try:
            import astrbot

            version = getattr(astrbot, "__version__", "")
        except Exception:
            pass
        parts = [
            str(sys.version_info.major),
            str(sys.version_info.minor),
            str(os.getpid()),
            version,
        ]
        return ":".join(parts)

    @staticmethod
    def build_runtime_metadata() -> dict:
        """Build full runtime metadata for each Agent run."""
        import subprocess
        import uuid

        # Lazy-init: one UUID per process
        if not hasattr(AgentEvidenceStore, "_cached_instance_id"):
            AgentEvidenceStore._cached_instance_id = f"inst-{uuid.uuid4().hex[:12]}"
        git_commit = ""
        try:
            r = subprocess.run(
                ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5
            )
            git_commit = r.stdout.strip()[:40] if r.returncode == 0 else ""
        except Exception:
            pass
        fingerprint = AgentEvidenceStore.build_runtime_fingerprint()
        return {
            "runtime_instance_id": AgentEvidenceStore._cached_instance_id,
            "runtime_fingerprint": fingerprint,
            "git_commit": git_commit,
            "workspace_hash": "",
            "config_hash": "",
            "plugin_catalog_hash": "",
            "pid": os.getpid(),
            "runtime_started_at": time.time(),
        }

    def ensure_no_zombie_runs(self, session_id: str) -> int:
        """Mark any unfinished runs as interrupted before starting a new one."""
        return self.mark_inflight_interrupted()

    def start_run(
        self,
        *,
        trace_id: str,
        session_id: str,
        principal_id: str,
        goal: str,
        runtime_instance_id: str | None = None,
        run_id: str | None = None,
        parent_trace_id: str = "",
        runtime_fingerprint: str = "",
        git_commit: str = "",
        workspace_hash: str = "",
        config_hash: str = "",
        plugin_catalog_hash: str = "",
        pid: int = 0,
        runtime_started_at: float = 0,
        is_test: bool = False,
        route: str,
    ) -> bool:
        """Create a bounded Agent run without reopening an existing trace.

        Args:
            trace_id: Stable identifier shared by all child attempts.
            session_id: Sanitized unified message origin.
            principal_id: Sanitized requester identity.
            goal: User goal; only a hash is persisted.
            runtime_instance_id: Runtime process identity owning the run. When
                omitted by a legacy caller, the process-stable runtime identity is
                used.
            run_id: Opaque run identity within the runtime instance. When omitted
                by a legacy caller, a deterministic ID derived from ``trace_id``
                is used.
            parent_trace_id: Optional predecessor trace for a new Runner
                invocation that shares an inbound event correlation.
            runtime_fingerprint: Compact runtime fingerprint.
            git_commit: Source commit identifier when available.
            workspace_hash: Bounded workspace identity hash.
            config_hash: Bounded configuration identity hash.
            plugin_catalog_hash: Bounded plugin catalog identity hash.
            pid: Runtime process identifier.
            runtime_started_at: Runtime process start timestamp.
            is_test: Whether the caller marks the run as a test run.
            route: Selected fast/standard/deep route.

        Returns:
            ``True`` when the run was created, or ``False`` for an exact retry.

        Raises:
            ValueError: If a required identity is empty or the trace is already
                associated with a different run or runtime instance.
        """

        normalized_trace_id = str(trace_id).strip()
        if not normalized_trace_id:
            raise ValueError("trace_id must be non-empty")
        if run_id is None:
            normalized_run_id = f"run-{normalized_trace_id}"
        else:
            normalized_run_id = str(run_id).strip()
        if runtime_instance_id is None:
            normalized_runtime_id = self.build_runtime_metadata()["runtime_instance_id"]
        else:
            normalized_runtime_id = str(runtime_instance_id).strip()
        if not normalized_run_id:
            raise ValueError("run_id must be non-empty")
        if not normalized_runtime_id:
            raise ValueError("runtime_instance_id must be non-empty")

        now = time.time()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO agent_runs(
                    trace_id, session_id, runtime_instance_id, run_id, parent_trace_id,
                    runtime_fingerprint, git_commit, workspace_hash, config_hash,
                    plugin_catalog_hash, pid, runtime_started_at, is_test,
                    principal_id, goal_hash, route, status, started_at,
                    run_phase, last_activity_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    'running', ?, 'RECEIVED', ?
                )
                ON CONFLICT(trace_id) DO NOTHING
                """,
                (
                    normalized_trace_id[:120],
                    str(session_id)[:300],
                    normalized_runtime_id[:120],
                    normalized_run_id[:120],
                    str(parent_trace_id).strip()[:120],
                    str(runtime_fingerprint)[:200],
                    str(git_commit)[:40],
                    str(workspace_hash)[:64],
                    str(config_hash)[:64],
                    str(plugin_catalog_hash)[:64],
                    int(pid),
                    float(runtime_started_at),
                    1 if is_test else 0,
                    str(principal_id)[:200],
                    self._hash(goal),
                    str(route)[:40],
                    now,
                    now,
                ),
            )
            if cursor.rowcount == 1:
                conn.commit()
                return True

            existing = conn.execute(
                """
                SELECT run_id, runtime_instance_id
                FROM agent_runs
                WHERE trace_id = ?
                """,
                (normalized_trace_id[:120],),
            ).fetchone()
            if existing is None:
                raise RuntimeError("run insert conflict could not be resolved")
            if (
                existing["run_id"] != normalized_run_id[:120]
                or existing["runtime_instance_id"] != normalized_runtime_id[:120]
            ):
                raise ValueError(
                    "trace_id association conflict: existing run_id or "
                    "runtime_instance_id does not match"
                )
            return False

    def claim_response_bundle(
        self,
        *,
        event_correlation_id: str,
        bundle_id: str,
        trace_id: str,
        run_id: str,
    ) -> bool:
        """Atomically assign one logical visible response bundle to an event.

        Args:
            event_correlation_id: Non-reversible identifier for one inbound event.
            bundle_id: Identifier shared by all segments of one logical response.
            trace_id: Trace owning the response bundle.
            run_id: Runner invocation owning the response bundle.

        Returns:
            ``True`` only for the first bundle, or later segments of that bundle.
        """

        values = {
            "event_correlation_id": str(event_correlation_id).strip()[:120],
            "bundle_id": str(bundle_id).strip()[:120],
            "trace_id": str(trace_id).strip()[:120],
            "run_id": str(run_id).strip()[:120],
        }
        if not all(values.values()):
            return False
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO response_bundles(
                    event_correlation_id, bundle_id, trace_id, run_id, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(event_correlation_id) DO NOTHING
                """,
                (*values.values(), time.time()),
            )
            if cursor.rowcount == 1:
                conn.commit()
                return True
            existing = conn.execute(
                """
                SELECT bundle_id, trace_id, run_id
                FROM response_bundles
                WHERE event_correlation_id = ?
                """,
                (values["event_correlation_id"],),
            ).fetchone()
            if existing is None:
                return False
            return (
                existing["bundle_id"] == values["bundle_id"]
                and existing["trace_id"] == values["trace_id"]
                and existing["run_id"] == values["run_id"]
            )

    def has_response_bundle(self, event_correlation_id: str) -> bool:
        """Return whether an event has already claimed a visible response bundle.

        Args:
            event_correlation_id: Non-reversible identifier for one inbound event.

        Returns:
            Whether a response bundle has already been claimed.
        """

        with self._lock, self._connect() as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM response_bundles WHERE event_correlation_id = ?",
                    (str(event_correlation_id).strip()[:120],),
                ).fetchone()
                is not None
            )

    def update_phase(
        self,
        trace_id: str,
        phase: str,
        *,
        step: int | None = None,
        plan: Any | None = None,
        deadline_at: float | None = None,
        reason: str = "",
    ) -> bool:
        """Update a run phase and its bounded execution metadata.

        Args:
            trace_id: Run identifier.
            phase: Current lifecycle phase.
            step: Optional planner or tool-loop step number.
            plan: Optional structured plan; only a JSON representation is stored.
            deadline_at: Optional absolute deadline.
            reason: Sanitized transition reason.

        Returns:
            ``True`` when the transition is accepted, otherwise ``False``.
        """

        values: list[Any] = [phase[:40], time.time()]
        assignments = ["run_phase=?", "last_activity_at=?"]
        if step is not None:
            assignments.append("current_step=?")
            values.append(max(0, int(step)))
        if plan is not None:
            assignments.append("plan_json=?")
            values.append(
                json.dumps(plan, ensure_ascii=False, sort_keys=True, default=str)[
                    :20000
                ]
            )
        if deadline_at is not None:
            assignments.append("deadline_at=?")
            values.append(float(deadline_at))
        if reason:
            assignments.append("terminal_reason=?")
            values.append(reason[:500])
        values.extend([trace_id[:120], phase[:40]])
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                f"""
                UPDATE agent_runs
                SET {", ".join(assignments)}
                WHERE trace_id=?
                  AND (
                    final_status IS NULL
                    OR final_status = ''
                    OR UPPER(?) IN (
                        'TERMINAL', 'COMPLETED', 'DEGRADED', 'PARTIAL', 'FAILED',
                        'CANCELLED', 'REJECTED', 'EXPIRED', 'INTERRUPTED'
                    )
                  )
                """,
                values,
            )
            conn.commit()
            return cursor.rowcount == 1

    def save_checkpoint(self, trace_id: str, checkpoint: Any) -> None:
        """Persist a bounded checkpoint for manual recovery."""

        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE agent_runs SET checkpoint_json=?, last_activity_at=? WHERE trace_id=?",
                (
                    json.dumps(
                        checkpoint, ensure_ascii=False, sort_keys=True, default=str
                    )[:30000],
                    time.time(),
                    trace_id[:120],
                ),
            )
            conn.commit()

    def mark_inflight_interrupted(self) -> int:
        """Mark non-terminal runs as interrupted after a process restart."""

        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET status='finished', final_status='INTERRUPTED',
                    run_phase='INTERRUPTED', terminal_reason='process_restart',
                    finished_at=?, last_activity_at=?
                WHERE status='running' AND final_status=''
                """,
                (time.time(), time.time()),
            )
            conn.commit()
            return int(cursor.rowcount)

    def finish_run(
        self,
        trace_id: str,
        final_status: str,
        *,
        reason: str = "",
        final_response: Any | None = None,
    ) -> bool:
        """Atomically transition a non-terminal run to its final status.

        Args:
            trace_id: Run identifier.
            final_status: Requested terminal status.
            reason: Sanitized terminal reason.
            final_response: Final response content; only a hash is persisted.

        Returns:
            ``True`` for the first terminal transition, otherwise ``False``.
        """

        normalized_status = str(final_status or "FAILED").upper()[:40]
        normalized_status = {
            "SUCCESS": "COMPLETED",
            "DIRECT_SENT": "COMPLETED",
            "LLM_ERROR": "FAILED",
            "ERROR": "FAILED",
            "ABORTED": "CANCELLED",
            "EMPTY": "DEGRADED",
        }.get(normalized_status, normalized_status)
        if normalized_status not in self.TERMINAL_STATUSES:
            normalized_status = "FAILED"
        now = time.time()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET status='finished', finished_at=?, final_status=?,
                    raw_final_status=?, run_phase=?, terminal_reason=?,
                    last_activity_at=?, final_response_hash=?
                WHERE trace_id = ?
                  AND (final_status IS NULL OR final_status = '')
                """,
                (
                    now,
                    normalized_status,
                    str(final_status or "")[:40],
                    normalized_status,
                    str(reason)[:500],
                    now,
                    self._hash(final_response) if final_response is not None else "",
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def cancel_run(self, trace_id: str, reason: str = "") -> bool:
        """Atomically cancel a run only while it is non-terminal.

        Args:
            trace_id: Run identifier.
            reason: Sanitized cancellation reason.

        Returns:
            ``True`` when cancellation won the terminal transition, otherwise
            ``False``.
        """

        now = time.time()
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET status='finished', finished_at=?, final_status='CANCELLED',
                    raw_final_status='CANCELLED', run_phase='CANCELLED',
                    terminal_reason=?, cancel_reason=?, last_activity_at=?
                WHERE trace_id = ?
                  AND (final_status IS NULL OR final_status = '')
                """,
                (
                    now,
                    str(reason)[:500],
                    str(reason)[:40],
                    now,
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def start_attempt(
        self,
        *,
        trace_id: str,
        run_id: str,
        runtime_instance_id: str,
        tool_name: str,
        tool_version: str = "",
        capability_id: str = "",
        plugin_id: str = "",
        arguments: dict[str, Any] | None = None,
    ) -> str:
        """Create a tool attempt bound to one live parent run.

        Args:
            trace_id: Parent Agent run identifier.
            run_id: Parent run identifier.
            runtime_instance_id: Parent runtime instance identifier.
            tool_name: Registered tool name.
            tool_version: Capability version.
            capability_id: Optional stable capability identifier.
            plugin_id: Optional stable plugin identifier.
            arguments: Runtime arguments; only a hash is stored.

        Returns:
            Opaque UUID attempt identifier.

        Raises:
            ValueError: If required identities are empty or no matching live
                parent run exists.
        """

        normalized_trace_id = str(trace_id).strip()
        normalized_run_id = str(run_id).strip()
        normalized_runtime_id = str(runtime_instance_id).strip()
        normalized_tool_name = str(tool_name).strip()
        if not normalized_trace_id:
            raise ValueError("trace_id must be non-empty")
        if not normalized_run_id:
            raise ValueError("run_id must be non-empty")
        if not normalized_runtime_id:
            raise ValueError("runtime_instance_id must be non-empty")
        if not normalized_tool_name:
            raise ValueError("tool_name must be non-empty")

        attempt_id = str(uuid4())
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tool_attempts(
                    attempt_id, trace_id, run_id, runtime_instance_id,
                    tool_name, tool_version, capability_id, plugin_id,
                    arguments_hash, status, execution_status, result_status,
                    result_valid, started_at, finished_at
                )
                SELECT ?, trace_id, run_id, runtime_instance_id,
                       ?, ?, ?, ?, ?, 'running', '', '', 0, ?, NULL
                FROM agent_runs
                WHERE trace_id = ?
                  AND run_id = ?
                  AND runtime_instance_id = ?
                  AND (final_status IS NULL OR final_status = '')
                """,
                (
                    attempt_id,
                    normalized_tool_name[:160],
                    str(tool_version)[:80],
                    str(capability_id)[:160],
                    str(plugin_id)[:160],
                    self._hash(arguments or {}),
                    time.time(),
                    normalized_trace_id[:120],
                    normalized_run_id[:120],
                    normalized_runtime_id[:120],
                ),
            )
            if cursor.rowcount != 1:
                raise ValueError(
                    "no matching non-terminal parent run for trace_id, run_id, "
                    "and runtime_instance_id"
                )
            conn.commit()
        return attempt_id

    def finish_attempt(
        self,
        *,
        attempt_id: str,
        execution_status: str = "",
        result_status: str = "unknown",
        result_valid: bool = False,
        delivery_status: str = "",
        cancel_reason: str = "",
        queue_wait_ms: int = 0,
        lease_wait_ms: int = 0,
        execution_ms: int = 0,
        delivery_ms: int = 0,
        error_code: str = "",
        output: Any = None,
    ) -> bool:
        """Atomically persist the first final result for an attempt.

        Args:
            attempt_id: Attempt identifier returned by :meth:`start_attempt`.
            execution_status: Tool execution outcome.
            result_status: Result classification; defaults to ``unknown``.
            result_valid: Explicit validity decision before evidence validation.
            delivery_status: Optional delivery outcome.
            cancel_reason: Optional cancellation category.
            queue_wait_ms: Queue wait duration in milliseconds.
            lease_wait_ms: Lease wait duration in milliseconds.
            execution_ms: Execution duration in milliseconds.
            delivery_ms: Delivery duration in milliseconds.
            error_code: Sanitized error category.
            output: Result content; only a hash is persisted.

        Returns:
            ``True`` for the first completion, otherwise ``False``.

        Raises:
            ValueError: If ``result_valid`` is ``None``.
        """

        if result_valid is None:
            raise ValueError("result_valid must be explicitly true or false")
        normalized_execution = str(execution_status).strip().lower()
        normalized_result = str(result_status or "unknown").strip().lower()
        forced_false_executions = {
            "failed",
            "timeout",
            "timed_out",
            "cancelled",
        }
        forced_false_results = {
            "empty",
            "invalid",
            "unavailable",
            "stale",
            "unknown",
            "unverified",
        }
        requested_valid = bool(result_valid)
        if (
            normalized_execution in forced_false_executions
            or normalized_result in forced_false_results
        ):
            requested_valid = False

        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE tool_attempts
                SET status='completed', finished_at=?, execution_status=?,
                    result_status=?, result_valid=CASE
                        WHEN ? = 1
                         AND EXISTS (
                            SELECT 1
                            FROM evidence_records AS evidence
                            WHERE evidence.attempt_id = tool_attempts.attempt_id
                              AND evidence.trace_id = tool_attempts.trace_id
                              AND evidence.content_hash <> ''
                              AND evidence.confidence > 0
                              AND LOWER(evidence.freshness) NOT IN (
                                  'stale', 'unknown', 'unavailable', 'unverified'
                              )
                         )
                        THEN 1 ELSE 0 END,
                    delivery_status=?, cancel_reason=?, queue_wait_ms=?,
                    lease_wait_ms=?, execution_ms=?, delivery_ms=?,
                    error_code=?, output_hash=?
                WHERE attempt_id = ?
                  AND status = 'running'
                  AND finished_at IS NULL
                """,
                (
                    time.time(),
                    normalized_execution[:40],
                    normalized_result[:40],
                    1 if requested_valid else 0,
                    str(delivery_status)[:40],
                    str(cancel_reason)[:40],
                    max(0, int(queue_wait_ms)),
                    max(0, int(lease_wait_ms)),
                    max(0, int(execution_ms)),
                    max(0, int(delivery_ms)),
                    str(error_code)[:120],
                    self._hash(output) if output is not None else "",
                    str(attempt_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def record_evidence(
        self,
        *,
        trace_id: str,
        attempt_id: str,
        source_name: str,
        content: Any,
        source_url: str = "",
        freshness: str = "unknown",
        confidence: float = 0.0,
    ) -> str:
        """Record a source reference without retaining raw tool output.

        Args:
            trace_id: Parent run identifier.
            attempt_id: Producing attempt identifier.
            source_name: Tool or provider name.
            content: Evidence payload; only a content hash is stored.
            source_url: Optional already-sanitized source URL.
            freshness: Freshness label such as ``live`` or ``stale``.
            confidence: Bounded evidence confidence.

        Returns:
            Opaque evidence identifier.
        """

        evidence_id = f"evidence-{secrets.token_hex(8)}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO evidence_records(
                    evidence_id, trace_id, attempt_id, source_type,
                    source_name, source_url, captured_at, freshness,
                    confidence, content_hash
                ) VALUES (?, ?, ?, 'tool_result', ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    trace_id[:120],
                    attempt_id[:120],
                    source_name[:160],
                    source_url[:500],
                    time.time(),
                    freshness[:40],
                    max(0.0, min(float(confidence), 1.0)),
                    self._hash(content),
                ),
            )
            conn.commit()
        return evidence_id

    def write_completion(self, trace_id: str, status: str, reason: str = "") -> bool:
        """Write completion-check metadata before the run becomes terminal.

        Args:
            trace_id: Run identifier.
            status: Completion-check status.
            reason: Sanitized completion reason.

        Returns:
            ``True`` when a live run was updated, otherwise ``False``.
        """

        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET completion_status=?, completion_reason=?, last_activity_at=?
                WHERE trace_id=?
                  AND (final_status IS NULL OR final_status = '')
                """,
                (
                    str(status)[:40],
                    str(reason)[:200],
                    time.time(),
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def write_reply(self, trace_id: str, text: str) -> bool:
        """Write reply metadata, including valid terminal post-processing.

        Runner success and abort paths currently finalize the run before they
        hash the sanitized reply, so this metadata is intentionally allowed as
        a terminal post-write.

        Args:
            trace_id: Run identifier.
            text: Sanitized reply text; only a hash and length are stored.

        Returns:
            ``True`` when the run exists, otherwise ``False``.
        """

        clean = str(text or "").strip()
        reply_hash = (
            hashlib.sha256(clean.encode("utf-8", errors="replace")).hexdigest()[:16]
            if clean
            else ""
        )
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET reply_text_hash=?, reply_length=?, last_activity_at=?
                WHERE trace_id=?
                """,
                (
                    reply_hash,
                    len(clean),
                    time.time(),
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def write_send(self, trace_id: str, status: str, message_ids: str = "") -> bool:
        """Write terminal-adjacent platform delivery metadata idempotently.

        Args:
            trace_id: Run identifier.
            status: Platform delivery status.
            message_ids: Comma-delimited or serialized platform message IDs.

        Returns:
            ``True`` when metadata changed, otherwise ``False`` for an exact
            retry, a missing run, or a rejected downgrade.

        Raises:
            ValueError: If ``CONFIRMED`` lacks IDs or conflicts with an already
                confirmed set of platform message IDs.
        """

        normalized_status = str(status).strip().upper()[:40]
        normalized_ids = str(message_ids or "").strip()[:500]
        if normalized_status == "CONFIRMED" and not normalized_ids:
            raise ValueError("CONFIRMED send_status requires platform_message_ids")

        with self._lock, self._connect() as conn:
            current = conn.execute(
                """
                SELECT send_status, platform_message_ids
                FROM agent_runs
                WHERE trace_id = ?
                """,
                (str(trace_id).strip()[:120],),
            ).fetchone()
            if current is None:
                return False
            current_status = str(current["send_status"] or "").upper()
            current_ids = str(current["platform_message_ids"] or "")
            if current_status == "CONFIRMED":
                if normalized_status == "CONFIRMED" and current_ids != normalized_ids:
                    raise ValueError(
                        "confirmed platform_message_ids cannot be overwritten"
                    )
                return False
            if current_status == normalized_status and current_ids == normalized_ids:
                return False

            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET send_status=?, platform_message_ids=?
                WHERE trace_id=? AND UPPER(send_status) <> 'CONFIRMED'
                """,
                (
                    normalized_status,
                    normalized_ids,
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def write_cancel(self, trace_id: str, reason: str) -> bool:
        """Write cancellation metadata without changing the run terminal state.

        Args:
            trace_id: Run identifier.
            reason: Sanitized cancellation reason.

        Returns:
            ``True`` when the run exists, otherwise ``False``.
        """

        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE agent_runs
                SET cancel_reason=?, last_activity_at=?
                WHERE trace_id=?
                """,
                (
                    str(reason)[:40],
                    time.time(),
                    str(trace_id).strip()[:120],
                ),
            )
            conn.commit()
            return cursor.rowcount == 1

    def start_attempt_v2(
        self,
        *,
        trace_id: str,
        run_id: str,
        runtime_instance_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> str:
        """Call the canonical attempt starter for legacy callers.

        Args:
            trace_id: Parent trace identifier.
            run_id: Parent run identifier.
            runtime_instance_id: Parent runtime instance identifier.
            tool_name: Registered tool name.
            arguments: Runtime arguments; only a hash is stored.

        Returns:
            Opaque UUID attempt identifier.
        """

        return self.start_attempt(
            trace_id=trace_id,
            run_id=run_id,
            runtime_instance_id=runtime_instance_id,
            tool_name=tool_name,
            arguments=arguments,
        )

    def finish_attempt_v2(
        self,
        attempt_id: str,
        *,
        execution_status: str = "",
        result_status: str = "unknown",
        result_valid: bool = False,
        delivery_status: str = "",
        cancel_reason: str = "",
        queue_wait_ms: int = 0,
        lease_wait_ms: int = 0,
        execution_ms: int = 0,
        delivery_ms: int = 0,
        error_code: str = "",
    ) -> bool:
        """Call the canonical attempt finisher for legacy callers.

        Args:
            attempt_id: Attempt identifier.
            execution_status: Tool execution outcome.
            result_status: Result classification.
            result_valid: Explicit validity decision.
            delivery_status: Optional delivery outcome.
            cancel_reason: Optional cancellation category.
            queue_wait_ms: Queue wait duration in milliseconds.
            lease_wait_ms: Lease wait duration in milliseconds.
            execution_ms: Execution duration in milliseconds.
            delivery_ms: Delivery duration in milliseconds.
            error_code: Sanitized error category.

        Returns:
            ``True`` for the first completion, otherwise ``False``.

        Raises:
            ValueError: If ``result_valid`` is ``None``.
        """

        return self.finish_attempt(
            attempt_id=attempt_id,
            execution_status=execution_status,
            result_status=result_status,
            result_valid=result_valid,
            delivery_status=delivery_status,
            cancel_reason=cancel_reason,
            queue_wait_ms=queue_wait_ms,
            lease_wait_ms=lease_wait_ms,
            execution_ms=execution_ms,
            delivery_ms=delivery_ms,
            error_code=error_code,
        )

    def try_claim_event(
        self, fingerprint: str, message_id: str, session_id: str, instance_id: str
    ) -> bool:
        """Atomically claim an event. Returns True if this is the first claim."""
        import sqlite3

        try:
            with self._lock, self._connect() as conn:
                conn.execute(
                    """INSERT OR IGNORE INTO processed_events(
                        event_fingerprint, platform_message_id, session_id,
                        first_seen_at, owner_runtime_instance_id, status
                    ) VALUES (?, ?, ?, ?, ?, 'PROCESSING')""",
                    (
                        fingerprint[:64],
                        message_id[:120],
                        session_id[:200],
                        time.time(),
                        instance_id[:120],
                    ),
                )
                conn.commit()
                return conn.total_changes > 0
        except sqlite3.OperationalError:
            return True  # table may not exist yet, allow through

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        """Return a sanitized trace summary for diagnostics.

        Args:
            trace_id: Run identifier.

        Returns:
            Trace, attempts and evidence metadata, or ``None``.
        """

        with self._lock, self._connect() as conn:
            run = conn.execute(
                "SELECT * FROM agent_runs WHERE trace_id = ?", (trace_id,)
            ).fetchone()
            if run is None:
                return None
            attempts = conn.execute(
                "SELECT * FROM tool_attempts WHERE trace_id=? ORDER BY started_at",
                (trace_id,),
            ).fetchall()
            evidence = conn.execute(
                "SELECT * FROM evidence_records WHERE trace_id=? ORDER BY captured_at",
                (trace_id,),
            ).fetchall()
        return {
            "run": dict(run),
            "attempts": [dict(item) for item in attempts],
            "evidence": [dict(item) for item in evidence],
        }


_evidence_store: AgentEvidenceStore | None = None


def get_agent_evidence_store() -> AgentEvidenceStore:
    """Return the process-wide Agent evidence store."""

    global _evidence_store
    if _evidence_store is None:
        _evidence_store = AgentEvidenceStore()
    return _evidence_store
