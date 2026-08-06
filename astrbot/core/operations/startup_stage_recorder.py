"""Redacted, marker-gated startup-stage diagnostics for Gate 5B."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
from pathlib import Path

from astrbot.core.agent.secure_runtime_directory import (
    WindowsSecureRuntimeDirectory,
    resolve_gate3d_runtime_directory,
)

STAGES = (
    "S0_PROCESS_ENTRY",
    "S1_MAIN_MODULE_IMPORTED",
    "S2_EVENT_LOOP_STARTED",
    "S3_CORE_LIFECYCLE_CONSTRUCTED",
    "S4_CORE_LIFECYCLE_INITIALIZE_STARTED",
    "S5_PLATFORM_MANAGER_INITIALIZE_STARTED",
    "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
    "S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED",
    "S8_AIOCQHTTP_LISTENER_TASK_CREATED",
    "S9_AIOCQHTTP_LISTENER_BIND_STARTED",
    "S10_LISTENER_6199_BOUND",
    "S11_ONEBOT_SESSION_CONNECTED",
    "S12_GATE3D_REBIND_STARTED",
    "S13_GATE3D_READY",
    "S14_GATE5B_AUTHORITY_READY",
    "S15_SHADOW_RUNTIME_READY",
)
STAGE_INDEX = {stage: index for index, stage in enumerate(STAGES)}
STATES = frozenset({"STARTED", "COMPLETED", "FAILED", "PENDING"})
FAILURE_CLASSES = frozenset(
    {
        "MAIN_IMPORT_FAILED",
        "EVENT_LOOP_NOT_STARTED",
        "LIFECYCLE_CONSTRUCTION_FAILED",
        "LIFECYCLE_INITIALIZATION_BLOCKED",
        "PLATFORM_MANAGER_NOT_STARTED",
        "PLATFORM_NOT_ENABLED",
        "PLATFORM_CONFIGURATION_INVALID",
        "PLATFORM_INSTANCE_NOT_CREATED",
        "LISTENER_TASK_NOT_CREATED",
        "LISTENER_TASK_NOT_SCHEDULED",
        "LISTENER_BIND_NOT_STARTED",
        "LISTENER_BIND_FAILED",
        "LISTENER_TASK_CANCELLED",
        "LISTENER_TASK_FAILED",
        "LISTENER_WAITING_EXTERNAL_DEPENDENCY",
        "STARTUP_TASK_DEADLOCK_SUSPECTED",
        "STARTUP_STAGE_TIMEOUT",
        "UNKNOWN_SANITIZED_INTERNAL_FAILURE",
    }
)


class StartupStageRecorder:
    """Append only redacted stage records for one explicitly marked run.

    Args:
        path: The exclusive NDJSON path owned by the diagnostic run.
        run_marker: The marker that enables diagnostics for this process.
        enabled: Whether the recorder may write; tests can inject a safe path.
    """

    def __init__(self, path: Path | None, run_marker: str, *, enabled: bool) -> None:
        self._path = path
        self._run_marker_hash = hashlib.sha256(run_marker.encode()).hexdigest()
        self._enabled = enabled and path is not None
        self._started_at = time.monotonic()
        self._sequence = 0
        self._highest_stage = -1
        self._stage_states: dict[str, str] = {}
        self._lock = threading.Lock()
        if self._enabled:
            try:
                assert self._path is not None
                if self._path.exists():
                    bootstrap = json.loads(
                        self._path.read_text(encoding="utf-8").splitlines()[0]
                    )
                    if bootstrap != {
                        "schema": 1,
                        "stage": "S0_BOOTSTRAP_STARTED",
                        "sequence": 0,
                        "state": "COMPLETED",
                        "run_marker_hash": self._run_marker_hash,
                        "elapsed_milliseconds": 0,
                        "failure_class": None,
                    }:
                        raise ValueError("invalid bootstrap trace")
                else:
                    self._path.parent.mkdir(parents=True, exist_ok=True)
                    fd = os.open(
                        self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
                    )
                    os.close(fd)
            except (OSError, ValueError, IndexError, json.JSONDecodeError):
                self._enabled = False

    @property
    def enabled(self) -> bool:
        """Whether this process has a writable diagnostic journal."""

        return self._enabled

    def record(
        self,
        stage: str,
        state: str,
        failure_class: str | None = None,
    ) -> bool:
        """Record one allowlisted startup transition without diagnostic text.

        Args:
            stage: One fixed Gate 5B startup stage.
            state: The allowlisted state for that stage.
            failure_class: An optional fixed, sanitized classification.

        Returns:
            Whether the transition was appended successfully.
        """

        if not self._enabled or stage not in STAGE_INDEX or state not in STATES:
            return False
        if failure_class is not None and failure_class not in FAILURE_CLASSES:
            return False
        with self._lock:
            stage_index = STAGE_INDEX[stage]
            previous_state = self._stage_states.get(stage)
            if stage_index > self._highest_stage + 1:
                return False
            if stage_index < self._highest_stage and not (
                previous_state == "STARTED" and state in {"COMPLETED", "FAILED"}
            ):
                return False
            if previous_state is not None:
                if previous_state not in {"STARTED", "PENDING"} or state not in {
                    "COMPLETED",
                    "FAILED",
                    "PENDING",
                }:
                    return False
            elif state not in {"STARTED", "PENDING"}:
                return False
            self._sequence += 1
            record = {
                "run_marker_hash": self._run_marker_hash,
                "stage": stage,
                "state": state,
                "monotonic_sequence": self._sequence,
                "elapsed_milliseconds": int(
                    (time.monotonic() - self._started_at) * 1000
                ),
                "failure_class": failure_class,
            }
            try:
                assert self._path is not None
                with self._path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps(record, separators=(",", ":")) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError:
                self._enabled = False
                return False
            self._stage_states[stage] = state
            self._highest_stage = max(self._highest_stage, stage_index)
            return True

    def record_listener_watchdog(
        self,
        *,
        task_exists: bool,
        task_done: bool,
        task_cancelled: bool,
        task_exception_present: bool,
        event_loop_running: bool,
        port_6199_listening: bool,
    ) -> bool:
        """Record one redacted listener-task observation.

        Args:
            task_exists: Whether the aiocqhttp task exists.
            task_done: Whether the task completed.
            task_cancelled: Whether the task was cancelled.
            task_exception_present: Whether the task has a sanitized exception.
            event_loop_running: Whether the current event loop is running.
            port_6199_listening: Whether the listener is known to be bound.

        Returns:
            Whether the observation was appended.
        """

        if not self._enabled:
            return False
        with self._lock:
            stage = "S9_AIOCQHTTP_LISTENER_BIND_STARTED"
            stage_index = STAGE_INDEX[stage]
            previous_state = self._stage_states.get(stage)
            if (
                stage_index > self._highest_stage + 1
                or stage_index < self._highest_stage
            ):
                return False
            if previous_state not in {None, "STARTED", "PENDING"}:
                return False
            self._sequence += 1
            record = {
                "run_marker_hash": self._run_marker_hash,
                "stage": stage,
                "state": "PENDING",
                "monotonic_sequence": self._sequence,
                "elapsed_milliseconds": int(
                    (time.monotonic() - self._started_at) * 1000
                ),
                "failure_class": None,
                "listener_task_exists": task_exists,
                "listener_task_done": task_done,
                "listener_task_cancelled": task_cancelled,
                "listener_task_exception_present": task_exception_present,
                "event_loop_running": event_loop_running,
                "port_6199_listening": port_6199_listening,
            }
            try:
                assert self._path is not None
                with self._path.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps(record, separators=(",", ":")) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError:
                self._enabled = False
                return False
            self._stage_states[stage] = "PENDING"
            self._highest_stage = max(self._highest_stage, stage_index)
            return True


_RECORDER: StartupStageRecorder | None = None


def get_startup_stage_recorder() -> StartupStageRecorder:
    """Return the marker-gated recorder without changing normal startup.

    Returns:
        The process-global recorder. Without a valid diagnostic marker it is
        disabled and all calls are no-ops.
    """

    global _RECORDER
    if _RECORDER is not None:
        return _RECORDER
    marker = os.environ.get("ASTRBOT_GATE5B_TEST_RUN_ID", "").strip()
    requested_path = os.environ.get("ASTRBOT_GATE5B_STARTUP_DIAGNOSTIC_PATH", "")
    if not marker or not requested_path:
        _RECORDER = StartupStageRecorder(None, marker, enabled=False)
        return _RECORDER
    try:
        root = resolve_gate3d_runtime_directory()
        expected = (
            root
            / "startup-diagnostics"
            / f"gate5b-startup-stage-{hashlib.sha256(marker.encode()).hexdigest()}.ndjson"
        )
        path = Path(requested_path)
        secure = WindowsSecureRuntimeDirectory(root).ensure()
        if not secure.ready or path != expected:
            raise ValueError("invalid diagnostic path")
    except Exception:
        _RECORDER = StartupStageRecorder(None, marker, enabled=False)
        return _RECORDER
    _RECORDER = StartupStageRecorder(path, marker, enabled=True)
    return _RECORDER


def is_current_process_listening_on_6199() -> bool:
    """Read the current process's IPv4 6199 listener state on Windows.

    Returns:
        Whether the Windows TCP table reports an IPv4 listener for the current
        process on port 6199. Unsupported platforms and read errors are false.
    """

    if os.name != "nt":
        return False
    try:
        from ctypes import Structure, WinDLL, byref, c_ulong, sizeof
        from ctypes.wintypes import DWORD

        class TcpRowOwnerPid(Structure):
            """Windows MIB_TCPROW_OWNER_PID layout."""

            _fields_ = [
                ("state", DWORD),
                ("local_addr", DWORD),
                ("local_port", DWORD),
                ("remote_addr", DWORD),
                ("remote_port", DWORD),
                ("owning_pid", DWORD),
            ]

        size = c_ulong(0)
        api = WinDLL("iphlpapi.dll").GetExtendedTcpTable
        result = api(None, byref(size), False, 2, 3, 0)
        if result not in {0, 122} or size.value == 0:
            return False
        buffer = (c_ulong * ((size.value + sizeof(c_ulong) - 1) // sizeof(c_ulong)))()
        if api(buffer, byref(size), False, 2, 3, 0) != 0:
            return False
        count = int(buffer[0])
        rows = (TcpRowOwnerPid * count).from_buffer(buffer, sizeof(DWORD))
        process_id = os.getpid()
        return any(
            row.owning_pid == process_id
            and socket.ntohs(row.local_port & 0xFFFF) == 6199
            for row in rows
        )
    except Exception:
        return False
