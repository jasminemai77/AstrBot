"""Artifact writer and concise terminal summary for QQ canary executions."""

from __future__ import annotations

import json
from pathlib import Path

from .models import CanaryReport
from .redaction import has_secret, redact_text


def write_report(
    report: CanaryReport,
    artifact_root: Path,
    offsets: dict[str, int] | None = None,
    replies: list[dict[str, object]] | None = None,
) -> tuple[Path, Path, Path]:
    """Write safe result, Markdown report, and relevant redacted log evidence.

    Args:
        report: Final canary report.
        artifact_root: Per-run artifact directory.
        offsets: Incremental log offsets captured before each send.
        replies: Redacted reply metadata; raw OneBot frames are excluded.

    Returns:
        Paths to result JSON, Markdown report, and evidence log.

    Raises:
        ValueError: If artifact content still appears to include a secret.
    """
    artifact_root.mkdir(parents=True, exist_ok=True)
    data = report.as_dict()
    rendered = json.dumps(data, ensure_ascii=False, indent=2)
    evidence_lines = [
        line for item in report.assertions for line in item.evidence_lines
    ]
    evidence = "\n".join(redact_text(line) for line in evidence_lines)
    if has_secret(rendered) or has_secret(evidence):
        raise ValueError("artifact redaction failed")
    result_path = artifact_root / "result.json"
    report_path = artifact_root / "report.md"
    evidence_path = artifact_root / "evidence.log"
    offsets_path = artifact_root / "stdout-offset.json"
    replies_path = artifact_root / "reply-evidence.json"
    result_path.write_text(rendered + "\n", encoding="utf-8")
    report_path.write_text(
        "# QQ Canary Report\n\n"
        f"- Run: `{report.run.run_id}`\n"
        f"- Suite: `{report.run.suite}`\n"
        f"- First failure: `{report.diagnosis.first_failure_boundary or 'NONE'}`\n"
        f"- Status: `{data['status']}`\n",
        encoding="utf-8",
    )
    evidence_path.write_text(evidence + ("\n" if evidence else ""), encoding="utf-8")
    offsets_path.write_text(
        json.dumps(offsets or {}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    replies_path.write_text(
        json.dumps(replies or [], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result_path, report_path, evidence_path


def terminal_summary(report: CanaryReport) -> str:
    """Render only redacted, machine-readable final summary fields.

    Args:
        report: Completed report.

    Returns:
        Multi-line final CLI summary.
    """
    values = {item.name: item.status.value for item in report.assertions}
    return "\n".join(
        (
            "QQ_CANARY_AUTOMATION_RESULT",
            f"run_id={report.run.run_id}",
            f"suite={report.run.suite}",
            f"precheck={report.precheck.value}",
            f"text_canary={report.text_canary.value}",
            f"native_search_canary={report.native_search_canary.value}",
            f"first_failure_boundary={report.diagnosis.first_failure_boundary or 'NONE'}",
            f"secondary_failures={','.join(report.diagnosis.secondary_failures) or 'NONE'}",
            f"duration_seconds={report.duration_seconds:.2f}",
            f"secret_redaction={report.secret_redaction.value}",
            f"status={report.as_dict()['status']}",
            f"focused_assertions={sum(value == 'PASS' for value in values.values())}/{len(values)}",
        )
    )
