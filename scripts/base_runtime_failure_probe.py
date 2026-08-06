"""Extract redacted failure structure from one base-runtime startup attempt."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Final

ROOT = Path(__file__).resolve().parents[1]
EXCEPTION_LINE = re.compile(
    r"(?m)^(?P<exception>[A-Za-z_]\w*(?:Error|Exception|Exit|Warning))(?:\s*:.*)?$"
)
FRAME_LINE = re.compile(
    r'\s*File "(?P<path>[^"]+)", line \d+, in (?P<function>[^\r\n]+)'
)
PRIVATE_OUTPUT_FIELDS: Final = (
    "process_created",
    "main_entry_reached",
    "process_exit_code_class",
    "exception_present",
    "top_exception_type",
    "exception_chain_types",
    "failing_module_family",
    "failing_frame_basename",
    "failing_function_name",
    "failure_class",
    "listener_6199_seen",
    "sensitive_plaintext_emitted",
    "raw_artifacts_deleted",
    "cleanup_complete",
)


def _listener_owned_by(process_id: int) -> bool:
    """Read the Windows TCP table without printing its contents.

    Args:
        process_id: Owned child process identifier.

    Returns:
        Whether that process owns an IPv4 TCP listener on port 6199.
    """
    try:
        completed = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    for line in completed.stdout.splitlines():
        columns = line.split()
        if len(columns) < 5:
            continue
        if (
            columns[1].rsplit(":", 1)[-1] == "6199"
            and columns[3].upper() == "LISTENING"
            and columns[4] == str(process_id)
        ):
            return True
    return False


def _module_family(frame_path: str) -> str:
    """Map a private traceback path to an allowlisted module family.

    Args:
        frame_path: Untrusted traceback file path held only in memory.

    Returns:
        One redacted module-family enum.
    """
    normalized = frame_path.replace("\\", "/").lower()
    basename = Path(frame_path).name.lower()
    if basename == "main.py":
        return "MAIN"
    if basename == "initial_loader.py":
        return "INITIAL_LOADER"
    if basename == "core_lifecycle.py":
        return "CORE_LIFECYCLE"
    if "platform/manager.py" in normalized:
        return "PLATFORM_MANAGER"
    if "aiocqhttp" in normalized:
        return "AIOCQHTTP"
    if "/db/" in normalized or basename in {"sqlite.py", "db.py"}:
        return "DATABASE"
    if "/config/" in normalized or "config" in basename:
        return "CONFIGURATION"
    if "site-packages" in normalized:
        return "DEPENDENCY"
    if basename in {"pathlib.py", "os.py", "shutil.py"}:
        return "FILESYSTEM"
    return "UNKNOWN"


def _failure_class(
    top_exception: str,
    module_family: str,
    function_name: str,
    *,
    timed_out: bool,
    exited_without_exception: bool,
) -> str:
    """Map extracted structure to one fixed base-runtime failure enum.

    Args:
        top_exception: Redacted terminal exception type.
        module_family: Redacted failing module family.
        function_name: Redacted failing function name.
        timed_out: Whether the owned process exceeded its bounded wait.
        exited_without_exception: Whether no exception structure was found.

    Returns:
        One fixed failure classification.
    """
    if timed_out:
        return "PROCESS_START_TIMEOUT"
    if top_exception in {"ImportError", "ModuleNotFoundError"}:
        return "DEPENDENCY_IMPORT_FAILED"
    if top_exception == "PermissionError":
        return "FILESYSTEM_PERMISSION_FAILED"
    if top_exception in {"FileNotFoundError", "JSONDecodeError", "KeyError"}:
        return "CONFIGURATION_LOAD_FAILED"
    if module_family == "DATABASE":
        return "DATABASE_INITIALIZATION_FAILED"
    if module_family == "MAIN":
        return "MAIN_ENTRY_FAILED"
    if module_family == "INITIAL_LOADER":
        return (
            "INITIAL_LOADER_INITIALIZATION_FAILED"
            if "initialize" in function_name.lower()
            else "INITIAL_LOADER_CONSTRUCTION_FAILED"
        )
    if module_family == "CORE_LIFECYCLE":
        return (
            "CORE_LIFECYCLE_INITIALIZATION_FAILED"
            if "initialize" in function_name.lower()
            else "CORE_LIFECYCLE_CONSTRUCTION_FAILED"
        )
    if module_family in {"PLATFORM_MANAGER", "AIOCQHTTP"}:
        return (
            "PLATFORM_MANAGER_INITIALIZATION_FAILED"
            if "initialize" in function_name.lower()
            else "PLATFORM_MANAGER_CONSTRUCTION_FAILED"
        )
    if exited_without_exception:
        return "PROCESS_EXITED_WITHOUT_EXCEPTION_EVIDENCE"
    return "UNKNOWN_SANITIZED_BASE_RUNTIME_FAILURE"


def extract_failure_structure(raw_output: str) -> dict[str, str | bool]:
    """Extract only safe traceback structure from protected raw output.

    Args:
        raw_output: Combined stdout and stderr retained only in memory.

    Returns:
        A redacted structure containing no exception message, source line, or
        absolute path.
    """
    exception_types = [
        match.group("exception") for match in EXCEPTION_LINE.finditer(raw_output)
    ]
    frames = [
        (match.group("path"), match.group("function").strip())
        for match in FRAME_LINE.finditer(raw_output)
    ]
    repository_frames = [
        frame
        for frame in frames
        if frame[0]
        .replace("\\", "/")
        .lower()
        .startswith(str(ROOT).replace("\\", "/").lower())
    ]
    frame_path, function_name = (
        repository_frames[-1] if repository_frames else ("", "UNKNOWN")
    )
    top_exception = exception_types[-1] if exception_types else "UNKNOWN"
    chain = list(dict.fromkeys(exception_types))
    return {
        "exception_present": bool(exception_types),
        "top_exception_type": top_exception,
        "exception_chain_types": ",".join(chain) if chain else "UNKNOWN",
        "failing_module_family": _module_family(frame_path),
        "failing_frame_basename": Path(frame_path).name if frame_path else "UNKNOWN",
        "failing_function_name": function_name or "UNKNOWN",
    }


def _cleanup_run_directory(run_directory: Path) -> tuple[bool, bool]:
    """Delete only the probe-owned directory and verify removal.

    Args:
        run_directory: Newly created, probe-owned protected directory.

    Returns:
        Whether raw artifacts and the full run directory were removed.
    """
    try:
        shutil.rmtree(run_directory)
    except OSError:
        pass
    raw_deleted = (
        not (run_directory / "stdout.raw").exists()
        and not (run_directory / "stderr.raw").exists()
    )
    return raw_deleted, not run_directory.exists()


def _format_evidence(evidence: dict[str, str | bool]) -> str:
    """Render only the allowlisted public evidence fields.

    Args:
        evidence: Redacted probe evidence.

    Returns:
        Newline-delimited, safe fixed fields.
    """
    rendered: list[str] = []
    for field in PRIVATE_OUTPUT_FIELDS:
        value = evidence[field]
        rendered.append(
            f"{field}={str(value).lower() if isinstance(value, bool) else value}"
        )
    return "\n".join(rendered)


def _safe_start_failure_evidence() -> dict[str, str | bool]:
    """Return fixed evidence when the probe cannot initialize itself.

    Returns:
        A complete redacted start-failure record without exception details.
    """
    return {
        "process_created": False,
        "main_entry_reached": False,
        "process_exit_code_class": "START_FAILED",
        "exception_present": False,
        "top_exception_type": "UNKNOWN",
        "exception_chain_types": "UNKNOWN",
        "failing_module_family": "FILESYSTEM",
        "failing_frame_basename": "UNKNOWN",
        "failing_function_name": "UNKNOWN",
        "failure_class": "FILESYSTEM_PERMISSION_FAILED",
        "listener_6199_seen": False,
        "sensitive_plaintext_emitted": False,
        "raw_artifacts_deleted": True,
        "cleanup_complete": True,
    }


def run_probe(timeout_seconds: int = 25) -> dict[str, str | bool]:
    """Run one isolated base-runtime process and return redacted evidence.

    Args:
        timeout_seconds: Maximum time to wait for the owned process.

    Returns:
        Fixed, redacted evidence. Raw output is deleted before this returns.
    """
    probe_root = Path(
        os.environ.get(
            "ASTRBOT_BASE_RUNTIME_PROBE_ROOT",
            str(ROOT / ".base-runtime-failure-probe"),
        )
    )
    run_directory = probe_root / uuid.uuid4().hex
    stdout_path = run_directory / "stdout.raw"
    stderr_path = run_directory / "stderr.raw"
    main_reached_path = run_directory / "main-reached.marker"
    child_temp = run_directory / "temp"
    child_local_app_data = run_directory / "localappdata"
    child_cache = run_directory / "pycache"
    child_environment = os.environ.copy()
    child_environment.update(
        {
            "ASTRBOT_ROOT": str(ROOT),
            "ASTRBOT_GATE5B_COMPOSITION_LAYER": "0",
            "TEMP": str(child_temp),
            "TMP": str(child_temp),
            "LOCALAPPDATA": str(child_local_app_data),
            "PYTHONPYCACHEPREFIX": str(child_cache),
            "ASTRBOT_BASE_RUNTIME_MAIN_MARKER": str(main_reached_path),
        }
    )
    child_code = (
        "import os\nimport runpy\nimport sys\nfrom pathlib import Path\n"
        "marker=Path(os.environ['ASTRBOT_BASE_RUNTIME_MAIN_MARKER'])\n"
        "root=Path(os.environ['ASTRBOT_ROOT'])\n"
        "def trace(frame,event,arg):\n"
        " if event=='call' and Path(frame.f_code.co_filename).name=='main.py':\n"
        "  marker.touch(exist_ok=True);sys.settrace(None)\n"
        " return trace\n"
        "sys.settrace(trace);runpy.run_path(str(root/'main.py'),run_name='__main__')"
    )
    process: subprocess.Popen[str] | None = None
    evidence: dict[str, str | bool] = {
        "process_created": False,
        "main_entry_reached": False,
        "process_exit_code_class": "START_FAILED",
        "exception_present": False,
        "top_exception_type": "UNKNOWN",
        "exception_chain_types": "UNKNOWN",
        "failing_module_family": "UNKNOWN",
        "failing_frame_basename": "UNKNOWN",
        "failing_function_name": "UNKNOWN",
        "failure_class": "UNKNOWN_SANITIZED_BASE_RUNTIME_FAILURE",
        "listener_6199_seen": False,
        "sensitive_plaintext_emitted": False,
        "raw_artifacts_deleted": False,
        "cleanup_complete": False,
    }
    try:
        run_directory.mkdir(parents=True, mode=0o700)
        os.chmod(run_directory, 0o700)
        child_temp.mkdir(mode=0o700)
        child_local_app_data.mkdir(mode=0o700)
        child_cache.mkdir(mode=0o700)
        with (
            stdout_path.open("w", encoding="utf-8", errors="replace") as stdout_file,
            stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file,
        ):
            process = subprocess.Popen(
                [
                    str(ROOT / ".venv" / "Scripts" / "python.exe"),
                    "-B",
                    "-c",
                    child_code,
                ],
                cwd=ROOT,
                env=child_environment,
                stdout=stdout_file,
                stderr=stderr_file,
                text=True,
            )
            evidence["process_created"] = True
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                evidence["main_entry_reached"] = main_reached_path.exists()
                evidence["listener_6199_seen"] = _listener_owned_by(process.pid)
                if evidence["listener_6199_seen"] or process.poll() is not None:
                    break
                time.sleep(0.25)
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                evidence["process_exit_code_class"] = "TIMEOUT"
            else:
                evidence["process_exit_code_class"] = (
                    "ZERO" if process.returncode == 0 else "NONZERO"
                )
        raw_output = (
            stdout_path.read_text(encoding="utf-8", errors="replace")
            + "\n"
            + stderr_path.read_text(encoding="utf-8", errors="replace")
        )
        structure = extract_failure_structure(raw_output)
        evidence.update(structure)
        evidence["failure_class"] = _failure_class(
            str(evidence["top_exception_type"]),
            str(evidence["failing_module_family"]),
            str(evidence["failing_function_name"]),
            timed_out=evidence["process_exit_code_class"] == "TIMEOUT",
            exited_without_exception=not bool(evidence["exception_present"]),
        )
    except OSError:
        evidence["process_exit_code_class"] = "START_FAILED"
        evidence["failure_class"] = "FILESYSTEM_PERMISSION_FAILED"
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        raw_deleted, cleanup_complete = _cleanup_run_directory(run_directory)
        evidence["raw_artifacts_deleted"] = raw_deleted
        evidence["cleanup_complete"] = cleanup_complete
    return evidence


def main() -> int:
    """Execute the single failure probe and print only redacted evidence.

    Returns:
        Zero because result classification is represented by fixed output fields.
    """
    try:
        evidence = run_probe()
    except Exception:
        evidence = _safe_start_failure_evidence()
    print(_format_evidence(evidence))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
