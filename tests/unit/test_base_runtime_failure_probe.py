"""Tests for redacted base-runtime failure extraction."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_probe_module():
    """Load the standalone diagnostic script without running a probe.

    Returns:
        The loaded probe module.
    """
    script = Path(__file__).parents[2] / "scripts" / "base_runtime_failure_probe.py"
    specification = importlib.util.spec_from_file_location(
        "base_runtime_failure_probe", script
    )
    assert specification is not None
    assert specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def test_secret_like_raw_text_is_never_rendered() -> None:
    """Verify formatter renders fields rather than protected raw output."""
    probe = _load_probe_module()
    raw = (
        'File "C:\\private\\config.py", line 9, in load\n'
        "PermissionError: token=secret-token-value"
    )
    evidence = probe.extract_failure_structure(raw)
    evidence.update(
        {
            "process_created": True,
            "main_entry_reached": True,
            "process_exit_code_class": "NONZERO",
            "failure_class": "FILESYSTEM_PERMISSION_FAILED",
            "listener_6199_seen": False,
            "sensitive_plaintext_emitted": False,
            "raw_artifacts_deleted": True,
            "cleanup_complete": True,
        }
    )
    rendered = probe._format_evidence(evidence)

    assert "secret-token-value" not in rendered
    assert "C:\\private" not in rendered
    assert "PermissionError" in rendered


def test_private_url_and_absolute_path_are_reduced_to_safe_structure() -> None:
    """Verify URL text and private paths cannot enter rendered evidence."""
    probe = _load_probe_module()
    raw = (
        f'File "{probe.ROOT / "main.py"}", line 10, in main\n'
        "RuntimeError: wss://private.example.invalid/token"
    )
    structure = probe.extract_failure_structure(raw)

    assert structure["failing_frame_basename"] == "main.py"
    assert structure["failing_function_name"] == "main"
    assert structure["failing_module_family"] == "MAIN"
    assert "private.example.invalid" not in probe._format_evidence(
        {
            **structure,
            "process_created": True,
            "main_entry_reached": True,
            "process_exit_code_class": "NONZERO",
            "failure_class": "UNKNOWN_SANITIZED_BASE_RUNTIME_FAILURE",
            "listener_6199_seen": False,
            "sensitive_plaintext_emitted": False,
            "raw_artifacts_deleted": True,
            "cleanup_complete": True,
        }
    )


def test_permission_error_maps_to_filesystem_permission_failure() -> None:
    """Map permission exceptions without reading their messages."""
    probe = _load_probe_module()
    assert (
        probe._failure_class(
            "PermissionError",
            "UNKNOWN",
            "UNKNOWN",
            timed_out=False,
            exited_without_exception=False,
        )
        == "FILESYSTEM_PERMISSION_FAILED"
    )


def test_file_not_found_maps_to_configuration_load_failure() -> None:
    """Map missing configuration evidence to the fixed failure enum."""
    probe = _load_probe_module()
    assert (
        probe._failure_class(
            "FileNotFoundError",
            "UNKNOWN",
            "UNKNOWN",
            timed_out=False,
            exited_without_exception=False,
        )
        == "CONFIGURATION_LOAD_FAILED"
    )


def test_import_error_maps_to_dependency_import_failure() -> None:
    """Map dependency import failure without preserving original output."""
    probe = _load_probe_module()
    assert (
        probe._failure_class(
            "ImportError",
            "UNKNOWN",
            "UNKNOWN",
            timed_out=False,
            exited_without_exception=False,
        )
        == "DEPENDENCY_IMPORT_FAILED"
    )


def test_exception_chain_types_are_collected_without_messages() -> None:
    """Retain only exception class names from a chained traceback."""
    probe = _load_probe_module()
    structure = probe.extract_failure_structure(
        "ValueError: hidden value\n\nDuring handling of the above exception:\n\nRuntimeError: hidden URL"
    )

    assert structure["exception_chain_types"] == "ValueError,RuntimeError"
    assert structure["top_exception_type"] == "RuntimeError"


def test_missing_traceback_has_fixed_exited_without_evidence_classification() -> None:
    """Fail closed when a nonzero process has no parseable exception structure."""
    probe = _load_probe_module()
    assert (
        probe._failure_class(
            "UNKNOWN",
            "UNKNOWN",
            "UNKNOWN",
            timed_out=False,
            exited_without_exception=True,
        )
        == "PROCESS_EXITED_WITHOUT_EXCEPTION_EVIDENCE"
    )


def test_timeout_has_fixed_classification() -> None:
    """Classify a bounded process timeout without preserving output."""
    probe = _load_probe_module()
    assert (
        probe._failure_class(
            "UNKNOWN",
            "UNKNOWN",
            "UNKNOWN",
            timed_out=True,
            exited_without_exception=False,
        )
        == "PROCESS_START_TIMEOUT"
    )


def test_cleanup_removes_only_the_probe_owned_directory(tmp_path: Path) -> None:
    """Delete raw outputs only beneath the explicitly supplied run directory."""
    probe = _load_probe_module()
    owned = tmp_path / "owned"
    unrelated = tmp_path / "unrelated.txt"
    owned.mkdir()
    (owned / "stdout.raw").write_text("private", encoding="utf-8")
    (owned / "stderr.raw").write_text("private", encoding="utf-8")
    unrelated.write_text("keep", encoding="utf-8")

    raw_deleted, cleanup_complete = probe._cleanup_run_directory(owned)

    assert raw_deleted is True
    assert cleanup_complete is True
    assert unrelated.read_text(encoding="utf-8") == "keep"
