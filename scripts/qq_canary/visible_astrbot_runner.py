"""Run AstrBot in a visible terminal while teeing sanitized logs to artifacts."""

from __future__ import annotations

import json
import re
import signal
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv-memory" / "Scripts" / "python.exe"
ARTIFACTS = ROOT / "artifacts"
STDOUT_LOG = ARTIFACTS / "qq-memory-pipeline-trace.stdout.log"
STDERR_LOG = ARTIFACTS / "qq-memory-pipeline-trace.stderr.log"
PROCESS_STATUS = ARTIFACTS / "astrbot-visible-process.json"
_SECRET_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]\s*|bearer\s+|access_token\s*[:=]\s*|token\s*[:=]\s*)([^\s,]+)"
)
_QQ_PATTERN = re.compile(r"(?<!\d)\d{8,12}(?!\d)")
_PREVIEW_PATTERN = re.compile(r"(?i)(preview\s*[=:]\s*)([^,\n]+)")


def _redact(line: str) -> str:
    """Remove credentials, full QQ identifiers, and message previews from a line.

    Args:
        line: An AstrBot stdout or stderr line.

    Returns:
        A safe representation suitable for the foreground and artifacts.
    """
    safe = _SECRET_PATTERN.sub(r"\1<redacted>", line)
    safe = _PREVIEW_PATTERN.sub(r"\1<redacted>", safe)
    return _QQ_PATTERN.sub(lambda match: f"****{match.group(0)[-4:]}", safe)


def _pump(stream: TextIO, log_path: Path, prefix: str) -> None:
    """Forward a stream concurrently to the foreground and one artifact file.

    Args:
        stream: Child-process standard stream to forward.
        log_path: File that receives the sanitized stream.
        prefix: Foreground label for the stream.
    """
    with log_path.open("a", encoding="utf-8", newline="") as log_file:
        for line in iter(stream.readline, ""):
            safe = _redact(line.rstrip("\r\n"))
            print(f"{prefix} {safe}", flush=True)
            log_file.write(safe + "\n")
            log_file.flush()


def main() -> int:
    """Start AstrBot and keep its sanitized output visible until it exits.

    Returns:
        The child process exit code.
    """
    if not PYTHON.is_file():
        print("VISIBLE_ASTRBOT_LAUNCHER_FAILED")
        print("reason=TARGET_VENV_PYTHON_NOT_FOUND")
        return 2
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    started_at = datetime.now(UTC).isoformat()
    process = subprocess.Popen(
        [str(PYTHON), "-X", "utf8", "-u", "-B", "main.py"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    PROCESS_STATUS.write_text(
        json.dumps(
            {
                "runner_pid": __import__("os").getpid(),
                "runner_started_at": started_at,
                "astrbot_child_pid": process.pid,
                "astrbot_started_at": datetime.now(UTC).isoformat(),
                "command_kind": "ASTRBOT_MAIN",
                "cwd_verified": True,
                "python_venv": "PASS",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print("VISIBLE_ASTRBOT_LAUNCHER_STARTED")
    print(f"astrbot_child_pid={process.pid}")
    print("python_venv=PASS")
    print(f"stdout_log={STDOUT_LOG}")
    print(f"stderr_log={STDERR_LOG}")
    stdout_thread = threading.Thread(
        target=_pump, args=(process.stdout, STDOUT_LOG, "[ASTRBOT-OUT]"), daemon=True
    )
    stderr_thread = threading.Thread(
        target=_pump, args=(process.stderr, STDERR_LOG, "[ASTRBOT-ERR]"), daemon=True
    )
    stdout_thread.start()
    stderr_thread.start()
    try:
        exit_code = process.wait()
    except KeyboardInterrupt:
        process.send_signal(signal.SIGINT)
        exit_code = process.wait()
    finally:
        stdout_thread.join()
        stderr_thread.join()
        status = json.loads(PROCESS_STATUS.read_text(encoding="utf-8"))
        status["runner_exit_code"] = exit_code
        status["astrbot_exit_code"] = exit_code
        status["failure_stage"] = (
            "ASTRBOT_STARTUP_EXITED" if exit_code else "NORMAL_EXIT"
        )
        PROCESS_STATUS.write_text(
            json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("VISIBLE_ASTRBOT_LAUNCHER_EXITED")
        print(f"astrbot_child_pid={process.pid}")
        print(f"exit_code={exit_code}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
