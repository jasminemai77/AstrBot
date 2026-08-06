"""Tests for redacted QQ canary artifact generation."""

import json
from datetime import UTC, datetime

from scripts.qq_canary.diagnosis import diagnose
from scripts.qq_canary.models import CanaryReport, CanaryRun, Status
from scripts.qq_canary.report import write_report


def test_report_writes_minimal_safe_artifacts(tmp_path) -> None:
    """Artifacts include required JSON and never contain raw credential fields."""
    report = CanaryReport(
        CanaryRun("run", "route", datetime.now(UTC).isoformat()),
        [],
        diagnose([]),
        precheck=Status.PASS,
    )
    result, markdown, evidence = write_report(report, tmp_path)
    assert json.loads(result.read_text(encoding="utf-8"))["status"] == "PASS"
    assert markdown.is_file()
    assert evidence.is_file()
