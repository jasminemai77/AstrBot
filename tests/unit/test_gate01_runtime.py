"""Gate 0 + Gate 1 tests: runtime fingerprint, DB fields, 10-run verification."""
import os, tempfile, time
from pathlib import Path
from astrbot.core.agent.evidence_store import AgentEvidenceStore


def test_build_runtime_metadata():
    meta = AgentEvidenceStore.build_runtime_metadata()
    assert meta["runtime_fingerprint"]
    assert ":" in meta["runtime_fingerprint"]
    assert meta["pid"] == os.getpid()
    assert meta["runtime_started_at"] > 0


def test_start_run_writes_all_fields():
    db = Path(tempfile.gettempdir()) / f"test_gate0_{os.getpid()}.db"
    store = AgentEvidenceStore(database_path=db)
    meta = store.build_runtime_metadata()
    store.start_run(
        trace_id="trace-gate0-1",
        session_id="test-session",
        principal_id="test-user",
        goal="gate0 test",
        run_id="run-gate0-1",
        runtime_fingerprint=meta["runtime_fingerprint"],
        git_commit=meta["git_commit"],
        pid=meta["pid"],
        runtime_started_at=meta["runtime_started_at"],
        is_test=True,
        route="standard",
    )
    t = store.get_trace("trace-gate0-1")
    r = t["run"]
    assert r["runtime_fingerprint"] == meta["runtime_fingerprint"]
    assert r["pid"] == meta["pid"]
    assert r["is_test"] == 1
    assert r["status_schema_version"] == 1


def test_ten_runs_with_fingerprints():
    db = Path(tempfile.gettempdir()) / f"test_gate0_10_{os.getpid()}.db"
    store = AgentEvidenceStore(database_path=db)
    meta = store.build_runtime_metadata()
    for i in range(10):
        store.start_run(
            trace_id=f"trace-gate0-{i}",
            session_id=f"session-{i % 3}",
            principal_id=f"user-{i % 5}",
            goal=f"test goal {i}",
            run_id=f"run-gate0-{i}",
            runtime_fingerprint=meta["runtime_fingerprint"],
            git_commit=meta["git_commit"],
            pid=meta["pid"],
            runtime_started_at=meta["runtime_started_at"],
            is_test=True,
            route="standard" if i % 2 == 0 else "fast",
        )
        store.finish_run(f"trace-gate0-{i}", "success")
    # Verify all 10 have fingerprints
    for i in range(10):
        t = store.get_trace(f"trace-gate0-{i}")
        r = t["run"]
        assert r["runtime_fingerprint"] == meta["runtime_fingerprint"], f"Run {i} missing fingerprint"
        assert r["run_id"] == f"run-gate0-{i}", f"Run {i} missing run_id"
        assert r["pid"] == meta["pid"], f"Run {i} wrong pid"
        assert r["is_test"] == 1, f"Run {i} not marked as test"
        assert r["final_status"] == "COMPLETED", f"Run {i} no terminal status"
    # Query by fingerprint
    count = sum(1 for i in range(10)
                if store.get_trace(f"trace-gate0-{i}")["run"]["runtime_fingerprint"] == meta["runtime_fingerprint"])
    assert count == 10, f"Only {count}/10 runs match fingerprint"


def test_migration_on_old_database():
    """Simulate migration: create table without new columns, then init store."""
    import sqlite3
    db = Path(tempfile.gettempdir()) / f"test_gate0_migrate_{os.getpid()}.db"
    # Create old-style table
    conn = sqlite3.connect(str(db))
    conn.execute("""CREATE TABLE agent_runs (
        trace_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
        principal_id TEXT NOT NULL, goal_hash TEXT NOT NULL,
        route TEXT NOT NULL, status TEXT NOT NULL,
        started_at REAL NOT NULL, finished_at REAL,
        final_status TEXT NOT NULL DEFAULT ''
    )""")
    conn.execute("INSERT INTO agent_runs VALUES ('old-trace','s','p','h','standard','finished',1.0,2.0,'success')")
    conn.commit()
    conn.close()
    # Now initialize store - should migrate
    store = AgentEvidenceStore(database_path=db)
    t = store.get_trace("old-trace")
    r = t["run"]
    # Old final_status=success should be preserved as raw
    assert r["final_status"] in ("success", "COMPLETED")  # preserved or normalized
    assert r.get("raw_final_status", "") == ""  # old data
    # New columns should exist
    assert "is_test" in r
    assert "git_commit" in r
    assert "send_status" in r


def test_is_test_filtering():
    db = Path(tempfile.gettempdir()) / f"test_gate0_filter_{os.getpid()}.db"
    store = AgentEvidenceStore(database_path=db)
    meta = store.build_runtime_metadata()
    for i in range(5):
        store.start_run(
            trace_id=f"trace-test-{i}", session_id="s", principal_id="u",
            goal="test", run_id=f"run-{i}",
            runtime_fingerprint=meta["runtime_fingerprint"],
            pid=meta["pid"], runtime_started_at=meta["runtime_started_at"],
            is_test=True, route="fast",
        )
        store.finish_run(f"trace-test-{i}", "success")
    for i in range(5, 8):
        store.start_run(
            trace_id=f"trace-prod-{i}", session_id="s", principal_id="u",
            goal="prod", run_id=f"run-{i}",
            runtime_fingerprint=meta["runtime_fingerprint"],
            pid=meta["pid"], runtime_started_at=meta["runtime_started_at"],
            is_test=False, route="fast",
        )
        store.finish_run(f"trace-prod-{i}", "success")
    # Count test runs
    test_count = 0
    prod_count = 0
    for i in range(8):
        t = store.get_trace(f"trace-{['test','prod'][1 if i>=5 else 0]}-{i}")
        if t["run"]["is_test"] == 1:
            test_count += 1
        else:
            prod_count += 1
    assert test_count == 5
    assert prod_count == 3
