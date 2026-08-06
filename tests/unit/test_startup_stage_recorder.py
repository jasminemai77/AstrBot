"""Offline coverage for the marker-gated Gate 5B startup recorder."""

from __future__ import annotations

import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from astrbot.core.operations.startup_stage_recorder import StartupStageRecorder
from astrbot.core.platform.manager import PlatformManager


def test_recorder_is_disabled_without_a_path() -> None:
    """An unmarked process cannot create diagnostic output."""

    recorder = StartupStageRecorder(None, "", enabled=False)

    assert recorder.enabled is False
    assert recorder.record("S0_PROCESS_ENTRY", "STARTED") is False


def test_recorder_continues_an_authenticated_bootstrap_trace(tmp_path) -> None:
    """The internal recorder appends only after the expected bootstrap S0."""

    path = tmp_path / "startup.ndjson"
    marker = "marker"
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "stage": "S0_BOOTSTRAP_STARTED",
                "sequence": 0,
                "state": "COMPLETED",
                "run_marker_hash": hashlib.sha256(marker.encode()).hexdigest(),
                "elapsed_milliseconds": 0,
                "failure_class": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    recorder = StartupStageRecorder(path, marker, enabled=True)

    assert recorder.enabled is True
    assert recorder.record("S0_PROCESS_ENTRY", "STARTED") is True


def test_recorder_enforces_order_and_redacts_values(tmp_path) -> None:
    """Only ordered, fixed records reach the exclusive NDJSON file."""

    path = tmp_path / "startup.ndjson"
    recorder = StartupStageRecorder(path, "marker", enabled=True)

    assert recorder.record("S1_MAIN_MODULE_IMPORTED", "STARTED") is False
    assert recorder.record("S0_PROCESS_ENTRY", "STARTED") is True
    assert recorder.record("S0_PROCESS_ENTRY", "COMPLETED") is True
    assert recorder.record("S0_PROCESS_ENTRY", "COMPLETED") is False
    assert recorder.record("S1_MAIN_MODULE_IMPORTED", "STARTED") is True
    assert recorder.record("S1_MAIN_MODULE_IMPORTED", "FAILED", "MAIN_IMPORT_FAILED")
    assert recorder.record("S2_EVENT_LOOP_STARTED", "STARTED", "secret-token") is False

    records = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert all(
        set(record)
        <= {
            "run_marker_hash",
            "stage",
            "state",
            "monotonic_sequence",
            "elapsed_milliseconds",
            "failure_class",
        }
        for record in records
    )
    assert '"marker"' not in path.read_text(encoding="utf-8")


def test_listener_watchdog_classifies_a_missing_or_failed_task(tmp_path) -> None:
    """Watchdog observations remain redacted and do not contain task details."""

    path = tmp_path / "startup.ndjson"
    recorder = StartupStageRecorder(path, "marker", enabled=True)
    for stage in (
        "S0_PROCESS_ENTRY",
        "S1_MAIN_MODULE_IMPORTED",
        "S2_EVENT_LOOP_STARTED",
        "S3_CORE_LIFECYCLE_CONSTRUCTED",
        "S4_CORE_LIFECYCLE_INITIALIZE_STARTED",
        "S5_PLATFORM_MANAGER_INITIALIZE_STARTED",
        "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
        "S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED",
        "S8_AIOCQHTTP_LISTENER_TASK_CREATED",
    ):
        assert recorder.record(stage, "STARTED")
        assert recorder.record(stage, "COMPLETED")
    assert recorder.record("S9_AIOCQHTTP_LISTENER_BIND_STARTED", "STARTED")

    assert recorder.record_listener_watchdog(
        task_exists=True,
        task_done=True,
        task_cancelled=False,
        task_exception_present=True,
        event_loop_running=True,
        port_6199_listening=False,
    )
    assert recorder.record(
        "S9_AIOCQHTTP_LISTENER_BIND_STARTED", "FAILED", "LISTENER_TASK_FAILED"
    )
    content = path.read_text(encoding="utf-8")
    assert "listener_task_exception_present" in content
    assert "Traceback" not in content


class _FakeAiocqhttpPlatform:
    """Offline aiocqhttp-shaped platform used only for task composition tests."""

    client_self_id = "diagnostic-platform"

    def __init__(self) -> None:
        self.release = asyncio.Event()

    def meta(self) -> SimpleNamespace:
        """Return the fixed adapter identity without a connection."""

        return SimpleNamespace(name="aiocqhttp")

    def run(self):
        """Return a listener-shaped coroutine that never binds a socket."""

        return self._run()

    async def _run(self) -> None:
        await self.release.wait()


@pytest.mark.asyncio
async def test_production_task_path_records_actual_task_and_port_observation(
    monkeypatch, tmp_path
) -> None:
    """The production manager records task entry and a real observer result."""

    recorder = StartupStageRecorder(tmp_path / "startup.ndjson", "marker", enabled=True)
    for stage in (
        "S0_PROCESS_ENTRY",
        "S1_MAIN_MODULE_IMPORTED",
        "S2_EVENT_LOOP_STARTED",
        "S3_CORE_LIFECYCLE_CONSTRUCTED",
        "S4_CORE_LIFECYCLE_INITIALIZE_STARTED",
        "S5_PLATFORM_MANAGER_INITIALIZE_STARTED",
        "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
        "S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED",
    ):
        assert recorder.record(stage, "STARTED")
        assert recorder.record(stage, "COMPLETED")
    monkeypatch.setattr(
        "astrbot.core.platform.manager.get_startup_stage_recorder", lambda: recorder
    )
    monkeypatch.setattr(
        "astrbot.core.platform.manager.is_current_process_listening_on_6199",
        lambda: True,
    )
    manager = PlatformManager(MagicMock(), asyncio.Queue())
    platform = _FakeAiocqhttpPlatform()

    manager._start_platform_task("diagnostic", platform)
    await asyncio.sleep(0.05)
    await manager._stop_platform_task(platform.client_self_id)

    records = [
        json.loads(line)
        for line in (tmp_path / "startup.ndjson")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert any(
        record["stage"] == "S9_AIOCQHTTP_LISTENER_BIND_STARTED"
        and record["state"] == "STARTED"
        for record in records
    )
    assert any(
        record["stage"] == "S10_LISTENER_6199_BOUND" and record["state"] == "COMPLETED"
        for record in records
    )
    assert any(record.get("port_6199_listening") is True for record in records)
