"""Marker-gated bootstrap that records a safe trace before AstrBot imports."""

from __future__ import annotations

import hashlib
import json
import os
import runpy
import sys
from pathlib import Path

EXIT_TRACE_MARKER_MISSING = 20
EXIT_TRACE_PATH_MISSING = 21
EXIT_TRACE_PARENT_INVALID = 22
EXIT_TRACE_EXCLUSIVE_CREATE_FAILED = 23
EXIT_TRACE_WRITE_FAILED = 24
EXIT_TRACE_FLUSH_FAILED = 25
EXIT_TRACE_READBACK_FAILED = 26
EXIT_MAIN_ENTRY_NOT_FOUND = 27
EXIT_MAIN_DISPATCH_FAILED = 28
EXIT_UNKNOWN_SANITIZED_BOOTSTRAP_FAILURE = 29


def _marker_hash(marker: str) -> str:
    """Return the non-reversible identifier for one diagnostic run.

    Args:
        marker: The private per-run marker.

    Returns:
        The SHA-256 digest used in the trace record.
    """

    return hashlib.sha256(marker.encode()).hexdigest()


def _write_bootstrap_record(marker: str, trace_path: Path) -> int:
    """Exclusively create and verify the first redacted trace record.

    Args:
        marker: The private per-run marker.
        trace_path: The wrapper-provided exclusive trace path.

    Returns:
        Zero on success or a fixed bootstrap exit code.
    """

    if not trace_path.parent.is_dir():
        return EXIT_TRACE_PARENT_INVALID
    record = {
        "schema": 1,
        "stage": "S0_BOOTSTRAP_STARTED",
        "sequence": 0,
        "state": "COMPLETED",
        "run_marker_hash": _marker_hash(marker),
        "elapsed_milliseconds": 0,
        "failure_class": None,
    }
    payload = (json.dumps(record, separators=(",", ":")) + "\n").encode()
    try:
        descriptor = os.open(trace_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError:
        return EXIT_TRACE_EXCLUSIVE_CREATE_FAILED
    try:
        written = os.write(descriptor, payload)
        if written != len(payload):
            return EXIT_TRACE_WRITE_FAILED
        try:
            os.fsync(descriptor)
        except OSError:
            return EXIT_TRACE_FLUSH_FAILED
    except OSError:
        return EXIT_TRACE_WRITE_FAILED
    finally:
        os.close(descriptor)
    try:
        parsed = json.loads(trace_path.read_text(encoding="utf-8").strip())
        if parsed != record:
            return EXIT_TRACE_READBACK_FAILED
    except (OSError, ValueError, json.JSONDecodeError):
        return EXIT_TRACE_READBACK_FAILED
    return 0


def _append_main_dispatch_record(marker: str, trace_path: Path) -> int:
    """Append the fixed pre-dispatch marker without importing AstrBot.

    Args:
        marker: The private per-run marker.
        trace_path: The bootstrap-owned trace file.

    Returns:
        Zero on success or a fixed sanitized write failure code.
    """

    record = {
        "schema": 1,
        "stage": "MAIN_DISPATCH_STARTED",
        "sequence": 1,
        "state": "COMPLETED",
        "run_marker_hash": _marker_hash(marker),
        "elapsed_milliseconds": 0,
        "failure_class": None,
    }
    try:
        with trace_path.open("ab") as handle:
            handle.write((json.dumps(record, separators=(",", ":")) + "\n").encode())
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        return EXIT_TRACE_WRITE_FAILED
    return 0


def main() -> int:
    """Write bootstrap evidence, then enter the unchanged formal main module.

    Returns:
        A fixed nonzero code for bootstrap failures; otherwise the formal
        ``main.py`` process behavior controls termination.
    """

    marker = os.environ.get("ASTRBOT_GATE5B_STARTUP_TRACE_RUN_MARKER", "").strip()
    trace_path_raw = os.environ.get("ASTRBOT_GATE5B_STARTUP_TRACE_PATH", "").strip()
    if not marker:
        return EXIT_TRACE_MARKER_MISSING
    if not trace_path_raw:
        return EXIT_TRACE_PATH_MISSING
    try:
        trace_path = Path(trace_path_raw)
    except (TypeError, ValueError):
        return EXIT_TRACE_PARENT_INVALID
    result = _write_bootstrap_record(marker, trace_path)
    if result:
        return result
    result = _append_main_dispatch_record(marker, trace_path)
    if result:
        return result
    if os.environ.get("ASTRBOT_GATE5B_STARTUP_TRACE_BOOTSTRAP_ONLY") == "1":
        return 0
    os.environ["ASTRBOT_GATE5B_TEST_RUN_ID"] = marker
    os.environ["ASTRBOT_GATE5B_STARTUP_DIAGNOSTIC_PATH"] = str(trace_path)
    root = Path(__file__).resolve().parents[1]
    main_path = root / "main.py"
    if not main_path.is_file():
        return EXIT_MAIN_ENTRY_NOT_FOUND
    try:
        sys.path.insert(0, str(root))
        runpy.run_path(str(main_path), run_name="__main__")
    except SystemExit:
        raise
    except Exception:
        return EXIT_MAIN_DISPATCH_FAILED
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(EXIT_UNKNOWN_SANITIZED_BOOTSTRAP_FAILURE)
