"""Offline coverage for the redacted Gate 5B startup diagnostic wrapper."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path


def test_startup_diagnostic_self_test_supports_spaces_and_redacts_output() -> None:
    """The PowerShell wrapper accepts the repository path without leaking it."""

    root = Path(__file__).resolve().parents[2]
    script = root / "scripts" / "gate5b_runtime_startup_diagnostic.ps1"
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-SelfTest",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stderr == ""
    fields = dict(
        line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line
    )
    assert set(fields) == {
        "startup_wrapper_validated",
        "python_child_created",
        "trace_marker_propagated",
        "trace_path_propagated",
        "bootstrap_record_written",
        "bootstrap_record_readable",
        "last_completed_stage",
        "first_incomplete_stage",
        "failure_class",
        "listener_task_exists",
        "listener_task_done",
        "listener_task_cancelled",
        "listener_task_exception_present",
        "listener_6199_seen",
        "onebot_session_seen",
        "runtime_authorization_created",
        "activation_request_created",
        "real_sender_call_count",
        "real_platform_send_count",
        "real_outbound_count",
        "trace_file_deleted",
        "stdout_file_deleted",
        "stderr_file_deleted",
        "owned_process_tree_stopped",
    }
    assert fields["startup_wrapper_validated"] == "true"
    assert fields["bootstrap_record_written"] == "true"
    assert fields["bootstrap_record_readable"] == "true"
    assert fields["trace_file_deleted"] == "true"
    assert fields["stdout_file_deleted"] == "true"
    assert fields["stderr_file_deleted"] == "true"
    assert str(root) not in completed.stdout
    assert "ASTRBOT_GATE5B_STARTUP_TRACE_RUN_MARKER=" not in completed.stdout


def test_startup_diagnostic_keeps_path_normalization_process_local() -> None:
    """The wrapper preserves a usable PATH without changing user or machine state."""

    root = Path(__file__).resolve().parents[2]
    source = (root / "scripts" / "gate5b_runtime_startup_diagnostic.ps1").read_text(
        encoding="utf-8"
    )

    assert 'SetEnvironmentVariable($key, $null, "Process")' in source
    assert 'SetEnvironmentVariable("Path", $pathValue, "Process")' in source
    assert "gate5b_startup_trace_bootstrap.py" in source
    assert "Get-BootstrapRecord" in source
    assert "Stop-OwnedProcessTree" in source


def test_bootstrap_writes_the_first_record_before_formal_main(tmp_path) -> None:
    """The bootstrap writes redacted S0 before it can import AstrBot."""

    root = Path(__file__).resolve().parents[2]
    bootstrap = root / "scripts" / "gate5b_startup_trace_bootstrap.py"
    trace = tmp_path / "startup.ndjson"
    environment = {
        "ASTRBOT_GATE5B_STARTUP_TRACE_RUN_MARKER": "marker-value",
        "ASTRBOT_GATE5B_STARTUP_TRACE_PATH": str(trace),
        "ASTRBOT_GATE5B_STARTUP_TRACE_BOOTSTRAP_ONLY": "1",
        "SENSITIVE_TEST_TOKEN": "must-not-leak",
    }
    completed = subprocess.run(
        [str(root / ".venv" / "Scripts" / "python.exe"), "-B", str(bootstrap)],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout == ""
    assert completed.stderr == ""
    records = [
        json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()
    ]
    assert records[0]["stage"] == "S0_BOOTSTRAP_STARTED"
    assert records[0]["state"] == "COMPLETED"
    assert records[1]["stage"] == "MAIN_DISPATCH_STARTED"
    assert "marker-value" not in trace.read_text(encoding="utf-8")
    assert "must-not-leak" not in completed.stdout
    assert "must-not-leak" not in completed.stderr


def test_bootstrap_rejects_an_existing_trace_file(tmp_path) -> None:
    """An existing trace cannot be overwritten by a new diagnostic run."""

    root = Path(__file__).resolve().parents[2]
    bootstrap = root / "scripts" / "gate5b_startup_trace_bootstrap.py"
    trace = tmp_path / "startup.ndjson"
    trace.write_text("historical", encoding="utf-8")
    environment = {
        "ASTRBOT_GATE5B_STARTUP_TRACE_RUN_MARKER": "marker-value",
        "ASTRBOT_GATE5B_STARTUP_TRACE_PATH": str(trace),
        "ASTRBOT_GATE5B_STARTUP_TRACE_BOOTSTRAP_ONLY": "1",
    }
    completed = subprocess.run(
        [str(root / ".venv" / "Scripts" / "python.exe"), "-B", str(bootstrap)],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert completed.returncode == 23
    assert completed.stdout == ""
    assert completed.stderr == ""
    assert trace.read_text(encoding="utf-8") == "historical"
