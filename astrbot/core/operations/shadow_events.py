"""Bounded, redacted persistence for Gate 4B SHADOW operations events."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from astrbot.core.agent.secure_runtime_directory import resolve_gate3d_runtime_directory

_ALLOWED_EVENTS = frozenset(
    {
        "MODE_TRANSITION",
        "SHADOW_OUTBOUND_DENIED",
        "UNEXPECTED_OUTBOUND",
        "PLATFORM_CONNECTED",
        "PLATFORM_DISCONNECTED",
        "READY_MANIFEST_CREATED",
        "READY_MANIFEST_REVOKED",
        "RUNTIME_STARTED",
        "RUNTIME_STOPPED",
        "RUNTIME_FORCED_STOP",
    }
)


def _hash(value: str) -> str:
    """Return a correlation hash without retaining the original value."""

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class PersistentShadowEventRecorder:
    """Append redacted bounded events after secure runtime storage is ready."""

    def __init__(
        self,
        directory: Path,
        maximum_events: int = 256,
        maximum_segments: int = 2,
    ) -> None:
        self._directory = Path(directory)
        self._path = self._directory / "shadow-events.ndjson"
        self._maximum_events = maximum_events
        self._maximum_segments = maximum_segments

    def record(self, event: str, run_identity: str) -> None:
        """Append one redacted event and fsync its durable bytes.

        Args:
            event: Allowlisted SHADOW operations event type.
            run_identity: Opaque current-run identity, retained only as a hash.

        Raises:
            OSError: If the secure event file cannot be appended safely.
            ValueError: If the event type is not part of the frozen vocabulary.
        """

        if event not in _ALLOWED_EVENTS:
            raise ValueError("unsupported SHADOW operations event")
        if not self._directory.is_dir():
            raise OSError("secure SHADOW event directory is unavailable")
        path = self._path
        for index in range(self._maximum_segments):
            candidate = self._path.with_stem(
                self._path.stem if index == 0 else f"{self._path.stem}.{index}"
            )
            if not candidate.exists():
                path = candidate
                break
            with candidate.open("r", encoding="utf-8") as stream:
                if sum(1 for _ in stream) < self._maximum_events:
                    path = candidate
                    break
        else:
            raise OSError("bounded SHADOW event capacity is exhausted")
        payload = {
            "event": event,
            "occurred_at": datetime.now(UTC).isoformat(),
            "run_hash": _hash(run_identity),
        }
        encoded = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY)
        try:
            os.write(descriptor, encoded)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def record_persistent_shadow_event(event: str, run_identity: str) -> None:
    """Write one event to the sole secure runtime directory.

    Args:
        event: Allowlisted SHADOW operations event type.
        run_identity: Opaque current-run identity, retained only as a hash.

    Raises:
        OSError: If the event cannot be persisted in the secure runtime root.
        ValueError: If the event type is not allowed.
    """

    PersistentShadowEventRecorder(resolve_gate3d_runtime_directory()).record(
        event, run_identity
    )


def invalidate_stopped_runtime_transients(stopped_pid: int) -> bool:
    """Remove only current transient files bound to one stopped runtime PID.

    Args:
        stopped_pid: PID already confirmed exited by the controlled stop path.

    Returns:
        Whether no current transient activation state remains for that PID.
    """

    directory = resolve_gate3d_runtime_directory()
    ready_path = directory / "ready.json"
    transients = (
        directory / "activate.request.json",
        directory / "activate.request.tmp",
        directory / "activate.processing.json",
    )
    if not ready_path.exists():
        return not any(path.exists() for path in transients)
    try:
        manifest = json.loads(ready_path.read_text(encoding="utf-8"))
        if int(manifest.get("pid", -1)) != stopped_pid:
            return False
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False
    for path in transients:
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if int(payload.get("pid", -1)) != stopped_pid:
                return False
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            return False
    for path in (ready_path, *transients):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    return True
