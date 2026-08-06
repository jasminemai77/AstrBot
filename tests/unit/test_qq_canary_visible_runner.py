"""Tests for the visible AstrBot process-role status contract."""

from pathlib import Path


def test_visible_runner_records_distinct_runner_and_child_roles() -> None:
    """The visible runner must not label its own PID as the AstrBot PID."""
    source = Path("scripts/qq_canary/visible_astrbot_runner.py").read_text(
        encoding="utf-8"
    )
    assert '"runner_pid"' in source
    assert '"astrbot_child_pid"' in source
    assert '"astrbot_exit_code"' in source
    assert '"command_kind": "ASTRBOT_MAIN"' in source
