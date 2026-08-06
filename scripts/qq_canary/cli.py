"""CLI for real, non-invasive QQ canary verification."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from .assertions import assert_native_search, assert_text
from .config import CanaryConfig, CanaryConfigurationError
from .diagnosis import diagnose
from .log_observer import LogObserver
from .models import AssertionResult, CanaryCase, CanaryReport, CanaryRun, Status
from .onebot_client import OneBotClient
from .report import terminal_summary, write_report

TEXT_CASE = CanaryCase("text", "只回复 APINEBULA_QQ_TEXT_OK，不要调用任何工具。", 90)
SEARCH_CASE = CanaryCase(
    "native_search", "搜索 Gemini API 最近一次官方更新，简要说明并给出来源。", 150
)


def _failure(name: str, boundary: str, actual: str) -> AssertionResult:
    """Create an immediate operational failure result.

    Args:
        name: Failed action name.
        boundary: Classified failure boundary.
        actual: Safe observed status.

    Returns:
        A failed assertion record.
    """
    return AssertionResult(name, Status.FAIL, "PASS", actual, [], boundary)


async def _run_case(
    client: OneBotClient, observer: LogObserver, case: CanaryCase
) -> tuple[list[AssertionResult], Status, dict[str, object]]:
    """Perform one real QQ send/reply/log-correlated case.

    Args:
        client: Local OneBot client.
        observer: Incremental AstrBot log observer.
        case: Canary case to execute.

    Returns:
        Case assertions, aggregate status, and redacted correlation metadata.
    """
    try:
        session = await observer.prearm()
        await asyncio.wait_for(session.ready.wait(), timeout=10)
        if session.task is None or session.task.done():
            raise RuntimeError("HARNESS_OBSERVER_NOT_READY")
    except Exception:
        return (
            [
                _failure(
                    f"{case.name}_observer", "HARNESS_OBSERVER_NOT_READY", "not ready"
                )
            ],
            Status.FAIL,
            {"case": case.name, "stdout_offset": 0, "stderr_offset": 0},
        )
    offsets = session.offsets
    sent = await client.send_private_message(case.message)
    if not sent.success or sent.completed_at is None:
        await observer.close_and_backfill(session, session.generation)
        return (
            [
                _failure(
                    f"{case.name}_send", "SEND_ACTION_FAILED", sent.error or "failed"
                )
            ],
            Status.FAIL,
            {
                "case": case.name,
                "stdout_offset": offsets.stdout,
                "stderr_offset": offsets.stderr,
            },
        )
    sent_at = datetime.fromisoformat(sent.completed_at)
    reply = None
    reply_error = None
    try:
        reply = await client.wait_for_reply(sent_at, case.timeout_seconds)
    except RuntimeError as exc:
        reply_error = str(exc)
    evidence = await observer.close_and_backfill(session, session.generation)
    if case.name == "text":
        results = assert_text(evidence, reply)
    else:
        results = assert_native_search(evidence, reply)
    if reply_error:
        results.append(_failure(f"{case.name}_reply", reply_error, reply_error))
    for result in results:
        result.evidence_lines.extend(evidence.lines[-20:])
    reply_data: dict[str, object] = {
        "case": case.name,
        "stdout_offset": offsets.stdout,
        "stderr_offset": offsets.stderr,
    }
    if reply is not None:
        reply_data.update(
            {
                "sender_hash": reply.sender_hash,
                "received_at": reply.received_at,
                "text_hash": reply.text_hash,
                "image_count": reply.image_count,
                "quote_reply": reply.quote_reply,
            }
        )
    return (
        results,
        Status.PASS
        if all(item.status == Status.PASS for item in results)
        else Status.FAIL,
        reply_data,
    )


async def _execute(
    args: argparse.Namespace,
) -> tuple[CanaryReport, tuple[Path, Path, Path] | None, int]:
    """Execute CLI precheck or route suite without production mutation.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Report, optional artifact paths, and process exit code.
    """
    started = time.monotonic()
    run = CanaryRun(
        uuid.uuid4().hex, getattr(args, "suite", "route"), datetime.now(UTC).isoformat()
    )
    try:
        config = CanaryConfig.from_environment()
    except CanaryConfigurationError as exc:
        assertion = _failure("configuration", "PRECHECK_FAILURE", type(exc).__name__)
        report = CanaryReport(
            run, [assertion], diagnose([assertion]), precheck=Status.FAIL
        )
        paths = write_report(report, Path("artifacts") / "qq-canary" / run.run_id)
        return report, paths, 2
    client = OneBotClient(config)
    try:
        await client.precheck()
        await client.verify_websocket()
    except RuntimeError as exc:
        boundary = str(exc) if str(exc).isupper() else "PRECHECK_FAILURE"
        assertion = _failure("peer_precheck", boundary, type(exc).__name__)
        report = CanaryReport(
            run, [assertion], diagnose([assertion]), precheck=Status.FAIL
        )
        paths = write_report(report, Path("artifacts") / "qq-canary" / run.run_id)
        return report, paths, 3 if boundary.startswith("PEER_") else 2
    if args.command == "precheck":
        report = CanaryReport(
            run,
            [],
            diagnose([]),
            precheck=Status.PASS,
            duration_seconds=time.monotonic() - started,
        )
        return report, None, 0
    observer = LogObserver(config.stdout_log, config.stderr_log)
    all_results: list[AssertionResult] = []
    text_results, text_status, text_reply = await _run_case(client, observer, TEXT_CASE)
    all_results.extend(text_results)
    await asyncio.sleep(config.message_interval_seconds)
    search_results, search_status, search_reply = await _run_case(
        client, observer, SEARCH_CASE
    )
    all_results.extend(search_results)
    report = CanaryReport(
        run,
        all_results,
        diagnose(all_results),
        text_status,
        search_status,
        Status.PASS,
        time.monotonic() - started,
    )
    artifact_root = Path("artifacts") / "qq-canary" / run.run_id
    paths = write_report(
        report,
        artifact_root,
        {
            "text_stdout": text_reply["stdout_offset"],
            "text_stderr": text_reply["stderr_offset"],
            "search_stdout": search_reply["stdout_offset"],
            "search_stderr": search_reply["stderr_offset"],
        },
        [text_reply, search_reply],
    )
    return report, paths, 0 if report.diagnosis.first_failure_boundary is None else 1


def main(argv: list[str] | None = None) -> int:
    """Parse commands, run the harness, and print no secrets.

    Args:
        argv: Optional arguments for testability.

    Returns:
        Documented harness exit code.
    """
    parser = argparse.ArgumentParser(description="Real QQ canary harness")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("precheck")
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument(
        "--suite", choices=("route", "readonly", "full"), default="route"
    )
    run_parser.add_argument("--authorize-memory-mutation", action="store_true")
    args = parser.parse_args(argv)
    if (
        args.command == "run"
        and args.suite == "full"
        and not args.authorize_memory_mutation
    ):
        print("MEMORY_MUTATION_NOT_AUTHORIZED")
        return 2
    report, paths, code = asyncio.run(_execute(args))
    print(terminal_summary(report))
    if paths:
        result, markdown, evidence = paths
        print(f"result_json_path={result}")
        print(f"report_path={markdown}")
        print(f"evidence_path={evidence}")
    return code


if __name__ == "__main__":
    sys.exit(main())
