"""Gate 2A schema convergence tests for AgentEvidenceStore."""

import sqlite3

from astrbot.core.agent.evidence_store import AgentEvidenceStore

EXPECTED_TABLES = {
    "agent_runs",
    "tool_attempts",
    "evidence_records",
    "processed_events",
    "response_bundles",
}


def _columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """Return the column names for a SQLite table.

    Args:
        conn: SQLite connection.
        table_name: Table to inspect.

    Returns:
        Set of column names.
    """

    return {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})")}


def test_fresh_schema_is_complete_and_uses_safe_defaults(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    AgentEvidenceStore(db_path)

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert EXPECTED_TABLES <= tables
        assert {"capability_id", "plugin_id"} <= _columns(conn, "tool_attempts")
        result_valid = {
            row[1]: row[4] for row in conn.execute("PRAGMA table_info(tool_attempts)")
        }
        assert str(result_valid["result_valid"]).strip("'\"") == "0"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_initialization_is_repeatable(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    AgentEvidenceStore(db_path)
    AgentEvidenceStore(db_path)

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
        assert EXPECTED_TABLES <= tables
        assert {
            "idx_agent_runs_identity",
            "idx_tool_attempts_trace",
            "idx_tool_attempts_identity",
            "idx_evidence_trace",
            "idx_evidence_attempt",
            "idx_processed_events_message",
        } <= indexes
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_legacy_schema_converges_incrementally_without_rewriting_rows(tmp_path) -> None:
    db_path = tmp_path / "evidence.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE agent_runs (
                trace_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                principal_id TEXT NOT NULL,
                goal_hash TEXT NOT NULL,
                route TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at REAL NOT NULL,
                finished_at REAL,
                final_status TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE tool_attempts (
                attempt_id TEXT PRIMARY KEY,
                trace_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                tool_version TEXT NOT NULL,
                arguments_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                result_valid INTEGER NOT NULL DEFAULT 1,
                started_at REAL NOT NULL,
                finished_at REAL
            );
            CREATE TABLE evidence_records (
                evidence_id TEXT PRIMARY KEY,
                trace_id TEXT NOT NULL,
                attempt_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_name TEXT NOT NULL,
                captured_at REAL NOT NULL,
                content_hash TEXT NOT NULL
            );
            INSERT INTO agent_runs(
                trace_id, session_id, principal_id, goal_hash, route, status,
                started_at, finished_at, final_status
            ) VALUES (
                'legacy-trace', 'session', 'user', 'goal-hash', 'standard',
                'finished', 10.0, 20.0, 'success'
            );
            INSERT INTO tool_attempts(
                attempt_id, trace_id, tool_name, tool_version, arguments_hash,
                status, result_valid, started_at, finished_at
            ) VALUES (
                'legacy-attempt', 'legacy-trace', 'legacy-tool', '1',
                'arguments-hash', 'failed', 1, 11.0, 12.0
            );
            """
        )

    AgentEvidenceStore(db_path)
    AgentEvidenceStore(db_path)

    with sqlite3.connect(db_path) as conn:
        assert EXPECTED_TABLES <= {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert {"capability_id", "plugin_id"} <= _columns(conn, "tool_attempts")
        run = conn.execute(
            """
            SELECT final_status, started_at, finished_at
            FROM agent_runs
            WHERE trace_id = 'legacy-trace'
            """
        ).fetchone()
        attempt = conn.execute(
            """
            SELECT status, result_valid, started_at, finished_at
            FROM tool_attempts
            WHERE attempt_id = 'legacy-attempt'
            """
        ).fetchone()
        assert run == ("success", 10.0, 20.0)
        assert attempt == ("failed", 1, 11.0, 12.0)


def test_processed_events_is_created_and_claims_are_idempotent(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")

    assert store.try_claim_event("fingerprint", "message-1", "session-1", "runtime-1")
    assert not store.try_claim_event(
        "fingerprint", "message-1", "session-1", "runtime-2"
    )

    with sqlite3.connect(tmp_path / "evidence.db") as conn:
        assert "processed_events" in {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_every_store_connection_enables_foreign_keys(tmp_path) -> None:
    store = AgentEvidenceStore(tmp_path / "evidence.db")

    with store._connect() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
