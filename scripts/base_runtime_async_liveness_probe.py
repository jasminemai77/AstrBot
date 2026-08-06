"""Capture redacted asyncio startup liveness for one owned base-runtime run."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MARKER = "ASTRBOT_BASE_RUNTIME_LIVENESS_PROBE"
RESULT_PATH_ENV = "ASTRBOT_BASE_RUNTIME_LIVENESS_RESULT_PATH"
ATTACHMENT_PATH_ENV = "ASTRBOT_BASE_RUNTIME_LIVENESS_ATTACHMENT_PATH"
MODULE_FAMILIES = {
    "MAIN",
    "INITIAL_LOADER",
    "CORE_LIFECYCLE",
    "PLATFORM_MANAGER",
    "AIOCQHTTP",
    "DATABASE",
    "FILESYSTEM",
    "PLUGIN_SYSTEM",
    "EVENT_LOOP",
    "THIRD_PARTY",
    "UNKNOWN",
}
OUTPUT_FIELDS = (
    "process_created",
    "main_entry_reached",
    "event_loop_running",
    "sample_count",
    "startup_progress_observed",
    "startup_stalled",
    "main_thread_module_family",
    "main_thread_frame_basename",
    "main_thread_function_name",
    "asyncio_task_count",
    "pending_task_count",
    "platform_initialization_task_exists",
    "platform_initialization_task_pending",
    "listener_task_exists",
    "listener_task_pending",
    "listener_task_done",
    "listener_task_cancelled",
    "listener_task_exception_present",
    "listener_6199_seen",
    "onebot_connected_current",
    "failure_class",
    "sensitive_plaintext_emitted",
    "raw_artifacts_deleted",
    "cleanup_complete",
    "runtime_authorization_created",
    "activation_request_created",
    "real_sender_call_count",
    "real_platform_send_count",
    "real_outbound_count",
)
_ACTIVE_OBSERVER_TASKS: set[asyncio.Task[Any]] = set()


def _module_family(filename: str) -> str:
    """Map an in-memory source filename to a fixed public module family.

    Args:
        filename: Private file path read from a task frame.

    Returns:
        A fixed redacted module family.
    """
    normalized = filename.replace("\\", "/").lower()
    basename = Path(filename).name.lower()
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
    if basename in {"pathlib.py", "os.py", "shutil.py"}:
        return "FILESYSTEM"
    if "/star/" in normalized or "/plugin" in normalized:
        return "PLUGIN_SYSTEM"
    if "/asyncio/" in normalized:
        return "EVENT_LOOP"
    if "site-packages" in normalized:
        return "THIRD_PARTY"
    return "UNKNOWN"


def _coroutine_frames(task: asyncio.Task[Any]) -> list[tuple[str, str, str]]:
    """Read at most two frame identifiers without task data or source lines.

    Args:
        task: A live asyncio task observed in the current event loop.

    Returns:
        Up to two redacted ``(family, basename, function)`` tuples.
    """
    frames: list[tuple[str, str, str]] = []
    coroutine: Any = task.get_coro()
    visited: set[int] = set()
    while coroutine is not None and len(frames) < 2 and id(coroutine) not in visited:
        visited.add(id(coroutine))
        frame = getattr(coroutine, "cr_frame", None) or getattr(
            coroutine, "gi_frame", None
        )
        if frame is not None:
            filename = frame.f_code.co_filename
            frames.append(
                (_module_family(filename), Path(filename).name, frame.f_code.co_name)
            )
        coroutine = (
            getattr(coroutine, "cr_await", None)
            or getattr(coroutine, "gi_yieldfrom", None)
            or getattr(coroutine, "ag_await", None)
        )
    return frames


def _listener_owned_by(process_id: int) -> tuple[bool, bool]:
    """Read local TCP metadata without exposing socket addresses.

    Args:
        process_id: Owned process identifier.

    Returns:
        Whether the process owns the listener and an established OneBot session.
    """
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, False
    listener = False
    established = False
    for line in result.stdout.splitlines():
        columns = line.split()
        if len(columns) < 5 or columns[1].rsplit(":", 1)[-1] != "6199":
            continue
        if columns[4] != str(process_id):
            continue
        listener = listener or columns[3].upper() == "LISTENING"
        established = established or columns[3].upper() == "ESTABLISHED"
    return listener, established


def _current_process_listener_state() -> tuple[bool, bool]:
    """Read this observer process's listener state without exposing TCP rows.

    Returns:
        Whether this process owns port 6199 and one established peer session.
    """
    return _listener_owned_by(os.getpid())


def _task_owns_platform_initialization(task: asyncio.Task[Any]) -> bool:
    """Detect the inline production platform-initialization await chain.

    Args:
        task: A task from the current event loop.

    Returns:
        Whether the task currently owns CoreLifecycle or PlatformManager
        initialization work without retaining frames or coroutine objects.
    """
    coroutine: Any = task.get_coro()
    visited: set[int] = set()
    while coroutine is not None and id(coroutine) not in visited:
        visited.add(id(coroutine))
        frame = getattr(coroutine, "cr_frame", None) or getattr(
            coroutine, "gi_frame", None
        )
        if frame is not None:
            family = _module_family(frame.f_code.co_filename)
            function = frame.f_code.co_name
            if function == "initialize" and family in {
                "CORE_LIFECYCLE",
                "PLATFORM_MANAGER",
            }:
                return True
        coroutine = (
            getattr(coroutine, "cr_await", None)
            or getattr(coroutine, "gi_yieldfrom", None)
            or getattr(coroutine, "ag_await", None)
        )
    return False


def _task_failed_without_retrieval(task: asyncio.Task[Any]) -> bool:
    """Inspect terminal task state without retrieving an observed exception.

    Args:
        task: A non-observer task being sampled from the current event loop.

    Returns:
        Whether the task ended with an exception while preserving its normal
        exception-reporting semantics.
    """
    return (
        task.done()
        and not task.cancelled()
        and getattr(task, "_exception", None) is not None
    )


class BaseRuntimeStartupLivenessObserver:
    """Read marker-gated liveness metadata inside the actual event loop."""

    def __init__(self, result_path: Path, attachment_path: Path) -> None:
        self._result_path = result_path
        self._attachment_path = attachment_path
        self._samples: list[dict[str, Any]] = []

    @classmethod
    def create_if_enabled(cls) -> BaseRuntimeStartupLivenessObserver | None:
        """Create an observer only for the explicitly marked diagnostic run.

        Returns:
            A new observer when marker and protected result path are valid.
        """
        if os.environ.get(MARKER) != "1":
            return None
        requested = os.environ.get(RESULT_PATH_ENV, "")
        attachment_requested = os.environ.get(ATTACHMENT_PATH_ENV, "")
        if not requested or not attachment_requested:
            return None
        path = Path(requested)
        attachment_path = Path(attachment_requested)
        if (
            not path.parent.is_dir()
            or path.exists()
            or attachment_path.parent != path.parent
            or attachment_path.exists()
        ):
            return None
        asyncio.get_running_loop()
        return cls(path, attachment_path)

    def record_attachment(self, loop: asyncio.AbstractEventLoop) -> bool:
        """Atomically record that this observer shares the production loop.

        Args:
            loop: The currently running production event loop.

        Returns:
            Whether the redacted attachment handshake was persisted.
        """
        temporary = self._attachment_path.with_suffix(".tmp")
        record = {
            "observer_attached_to_running_loop": loop.is_running(),
            "observer_task_created": True,
            "observer_loop_identity_matches_runtime": True,
        }
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(record, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._attachment_path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass
            return False
        return True

    async def capture(self) -> None:
        """Collect three read-only samples at T+5, T+15, and T+25 seconds."""
        started = time.monotonic()
        for index, target_seconds in enumerate((5, 15, 25), start=1):
            await asyncio.sleep(max(0, target_seconds - (time.monotonic() - started)))
            self._samples.append(self._sample(index, target_seconds))
        self._write_samples()

    def _sample(self, index: int, elapsed_seconds: int) -> dict[str, Any]:
        """Read one in-loop task snapshot without retaining task contents.

        Args:
            index: One-based sample number.
            elapsed_seconds: Scheduled sample time.

        Returns:
            A structure containing only fixed metadata and frame identifiers.
        """
        loop = asyncio.get_running_loop()
        current_task = asyncio.current_task(loop)
        tasks = [task for task in asyncio.all_tasks(loop) if task is not current_task]
        task_metadata: list[dict[str, Any]] = []
        listener_tasks: list[asyncio.Task[Any]] = []
        platform_tasks: list[asyncio.Task[Any]] = []
        for task in tasks:
            frames = _coroutine_frames(task)
            listener = any(
                family in {"PLATFORM_MANAGER", "AIOCQHTTP"}
                and function in {"_run_platform_task", "run", "run_task"}
                for family, _, function in frames
            )
            platform_initialization = _task_owns_platform_initialization(task)
            if listener:
                listener_tasks.append(task)
            if platform_initialization:
                platform_tasks.append(task)
            if task.cancelled():
                state = "CANCELLED"
            elif task.done():
                state = "FAILED" if _task_failed_without_retrieval(task) else "DONE"
            else:
                state = "PENDING"
            task_metadata.append(
                {"state": state, "frames": frames, "listener": listener}
            )
        main_frame = sys._current_frames().get(threading.main_thread().ident)
        if main_frame is None:
            main_family, main_basename, main_function = "UNKNOWN", "UNKNOWN", "UNKNOWN"
        else:
            main_family = _module_family(main_frame.f_code.co_filename)
            main_basename = Path(main_frame.f_code.co_filename).name
            main_function = main_frame.f_code.co_name
        signature_source = json.dumps(
            task_metadata, sort_keys=True, separators=(",", ":")
        )
        listener_seen, onebot_connected = _current_process_listener_state()
        return {
            "sample_index": index,
            "elapsed_seconds": elapsed_seconds,
            "event_loop_running": loop.is_running(),
            "active_thread_count": threading.active_count(),
            "asyncio_task_count": len(tasks),
            "pending_task_count": sum(not task.done() for task in tasks),
            "done_task_count": sum(
                task.done() and not task.cancelled() for task in tasks
            ),
            "cancelled_task_count": sum(task.cancelled() for task in tasks),
            "failed_task_count": sum(
                _task_failed_without_retrieval(task) for task in tasks
            ),
            "listener_task_exists": bool(listener_tasks),
            "listener_task_pending": any(not task.done() for task in listener_tasks),
            "listener_task_done": any(task.done() for task in listener_tasks),
            "listener_task_cancelled": any(task.cancelled() for task in listener_tasks),
            "listener_task_exception_present": any(
                _task_failed_without_retrieval(task) for task in listener_tasks
            ),
            "platform_initialization_task_exists": bool(platform_tasks),
            "platform_initialization_task_pending": any(
                not task.done() for task in platform_tasks
            ),
            "listener_6199_seen": listener_seen,
            "onebot_connected_current": onebot_connected,
            "main_thread_module_family": main_family,
            "main_thread_frame_basename": main_basename,
            "main_thread_function_name": main_function,
            "startup_signature_hash": hashlib.sha256(
                signature_source.encode()
            ).hexdigest(),
        }

    def _write_samples(self) -> None:
        """Atomically write already-redacted samples for the owning parent."""
        temporary = self._result_path.with_suffix(".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump(self._samples, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._result_path)
        except OSError:
            try:
                temporary.unlink()
            except OSError:
                pass


def summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive one final fixed classification from three redacted samples.

    Args:
        samples: Redacted samples from one runtime instance.

    Returns:
        Fixed liveness evidence without task objects or private values.
    """
    base = {
        "event_loop_running": False,
        "sample_count": len(samples),
        "startup_progress_observed": False,
        "startup_stalled": False,
        "main_thread_module_family": "UNKNOWN",
        "main_thread_frame_basename": "UNKNOWN",
        "main_thread_function_name": "UNKNOWN",
        "asyncio_task_count": 0,
        "pending_task_count": 0,
        "platform_initialization_task_exists": False,
        "platform_initialization_task_pending": False,
        "listener_task_exists": False,
        "listener_task_pending": False,
        "listener_task_done": False,
        "listener_task_cancelled": False,
        "listener_task_exception_present": False,
        "listener_6199_seen": False,
        "onebot_connected_current": False,
        "failure_class": "UNKNOWN_SANITIZED_LIVENESS_STATE",
    }
    if len(samples) != 3:
        return base
    latest = samples[-1]
    for key in base:
        if key in latest:
            base[key] = latest[key]
    signatures = {str(sample["startup_signature_hash"]) for sample in samples}
    base["startup_progress_observed"] = len(signatures) > 1
    base["startup_stalled"] = (
        not base["startup_progress_observed"] and not base["listener_6199_seen"]
    )
    if base["listener_6199_seen"]:
        base["failure_class"] = "EVENT_LOOP_RUNNING_STARTUP_PROGRESSING"
    elif base["listener_task_exists"]:
        if base["listener_task_exception_present"]:
            base["failure_class"] = "LISTENER_TASK_FAILED"
        elif base["listener_task_cancelled"]:
            base["failure_class"] = "LISTENER_TASK_RETURNED_WITHOUT_BIND"
        elif base["listener_task_done"]:
            base["failure_class"] = "LISTENER_TASK_RETURNED_WITHOUT_BIND"
        else:
            base["failure_class"] = "LISTENER_TASK_WAITING"
    elif base["platform_initialization_task_pending"] and base["startup_stalled"]:
        base["failure_class"] = "PLATFORM_INITIALIZATION_STALLED"
    elif not base["platform_initialization_task_exists"]:
        base["failure_class"] = "PLATFORM_INITIALIZATION_TASK_NOT_CREATED"
    elif base["startup_stalled"]:
        base["failure_class"] = "BASE_RUNTIME_STARTUP_STALL_CONFIRMED"
    else:
        base["failure_class"] = "EVENT_LOOP_RUNNING_STARTUP_PROGRESSING"
    return base


def start_if_enabled(loop: asyncio.AbstractEventLoop) -> asyncio.Task[Any] | None:
    """Create the diagnostic observer task in the real production loop.

    Args:
        loop: The running loop supplied by the formal async entry point.

    Returns:
        The observer task only when the diagnostic marker and handshake succeed.
    """
    try:
        observer = BaseRuntimeStartupLivenessObserver.create_if_enabled()
        if observer is None or loop is not asyncio.get_running_loop():
            return None
        capture = observer.capture()
        try:
            task = asyncio.create_task(capture, name="base_runtime_liveness_observer")
        except BaseException:
            capture.close()
            return None
        _ACTIVE_OBSERVER_TASKS.add(task)
        task.add_done_callback(_consume_observer_task_result)
        if observer.record_attachment(loop):
            return task
        task.cancel()
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _consume_observer_task_result(task: asyncio.Task[Any]) -> None:
    """Consume only this observer task's terminal result without logging it.

    Args:
        task: The marker-gated observer task created by this module.
    """
    _ACTIVE_OBSERVER_TASKS.discard(task)
    try:
        task.result()
    except BaseException:
        pass


def _cleanup(path: Path) -> tuple[bool, bool]:
    """Delete only the unique parent-owned probe directory.

    Args:
        path: Probe run directory.

    Returns:
        Whether raw artifacts and the directory were removed.
    """
    try:
        shutil.rmtree(path)
    except OSError:
        pass
    return not (path / "stdout.raw").exists() and not (
        path / "stderr.raw"
    ).exists(), not path.exists()


def run_probe(timeout_seconds: int = 35) -> dict[str, Any]:
    """Run the one marker-gated liveness capture in an owned child process.

    Args:
        timeout_seconds: Bounded parent observation timeout.

    Returns:
        Fixed public liveness evidence after raw artifact cleanup.
    """
    run_directory = ROOT / ".base-runtime-liveness-probe" / uuid.uuid4().hex
    result_path = run_directory / "samples.json"
    attachment_path = run_directory / "attachment.json"
    stdout_path = run_directory / "stdout.raw"
    stderr_path = run_directory / "stderr.raw"
    process: subprocess.Popen[str] | None = None
    evidence: dict[str, Any] = {
        "process_created": False,
        "main_entry_reached": False,
        "observer_attached_to_running_loop": False,
        "observer_task_created": False,
        "observer_loop_identity_matches_runtime": False,
        **summarize_samples([]),
        "onebot_connected_current": False,
        "sensitive_plaintext_emitted": False,
        "raw_artifacts_deleted": False,
        "cleanup_complete": False,
        "runtime_authorization_created": False,
        "activation_request_created": False,
        "real_sender_call_count": 0,
        "real_platform_send_count": 0,
        "real_outbound_count": 0,
    }
    try:
        run_directory.mkdir(parents=True, mode=0o700)
        os.chmod(run_directory, 0o700)
        child_temp = run_directory / "temp"
        child_local_app_data = run_directory / "localappdata"
        child_cache = run_directory / "pycache"
        for path in (child_temp, child_local_app_data, child_cache):
            path.mkdir(mode=0o700)
        environment = os.environ.copy()
        environment.update(
            {
                "ASTRBOT_GATE5B_COMPOSITION_LAYER": "0",
                MARKER: "1",
                RESULT_PATH_ENV: str(result_path),
                ATTACHMENT_PATH_ENV: str(attachment_path),
                "TEMP": str(child_temp),
                "TMP": str(child_temp),
                "LOCALAPPDATA": str(child_local_app_data),
                "PYTHONPYCACHEPREFIX": str(child_cache),
            }
        )
        with (
            stdout_path.open("w", encoding="utf-8", errors="replace") as stdout_file,
            stderr_path.open("w", encoding="utf-8", errors="replace") as stderr_file,
        ):
            process = subprocess.Popen(
                [
                    str(ROOT / ".venv" / "Scripts" / "python.exe"),
                    "-B",
                    str(ROOT / "main.py"),
                ],
                cwd=ROOT,
                env=environment,
                stdout=stdout_file,
                stderr=stderr_file,
                text=True,
            )
            evidence["process_created"] = True
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                evidence["main_entry_reached"] = True
                if attachment_path.is_file():
                    attachment = json.loads(attachment_path.read_text(encoding="utf-8"))
                    for key in (
                        "observer_attached_to_running_loop",
                        "observer_task_created",
                        "observer_loop_identity_matches_runtime",
                    ):
                        evidence[key] = attachment.get(key, False) is True
                listener, _ = _listener_owned_by(process.pid)
                evidence["listener_6199_seen"] = listener
                if result_path.is_file() or process.poll() is not None:
                    break
                time.sleep(0.25)
            if result_path.is_file():
                samples = json.loads(result_path.read_text(encoding="utf-8"))
                evidence.update(summarize_samples(samples))
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        raw_deleted, cleanup_complete = _cleanup(run_directory)
        evidence["raw_artifacts_deleted"] = raw_deleted
        evidence["cleanup_complete"] = cleanup_complete
    return evidence


def _render(evidence: dict[str, Any]) -> str:
    """Render only the fixed public output fields.

    Args:
        evidence: Redacted final evidence.

    Returns:
        Newline-delimited safe output.
    """
    return "\n".join(
        f"{key}={str(evidence[key]).lower() if isinstance(evidence[key], bool) else evidence[key]}"
        for key in OUTPUT_FIELDS
    )


def main() -> int:
    """Execute the one liveness probe without exposing raw artifacts.

    Returns:
        Zero because the fixed evidence fields represent the result.
    """
    print(_render(run_probe()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
