"""Offline tests for persistent and runtime platform readiness semantics."""

from __future__ import annotations

from pathlib import Path

import pytest

from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.operations.base_runtime_readiness import (
    PersistentConfigurationReadiness,
    PersistentConfigurationStatus,
    RuntimePlatformReadiness,
    RuntimePlatformStatus,
)


def test_enabled_persistent_platform_and_unstarted_runtime_are_distinct() -> None:
    """Keep valid configuration separate from absent runtime instances."""

    persistent = PersistentConfigurationReadiness.from_mapping(
        {"platform": [{"type": "aiocqhttp", "enable": True}]}
    )
    runtime = RuntimePlatformReadiness.from_observation(runtime_initialized=False)

    assert persistent.persistent_config_parseable
    assert persistent.enabled_platform_count == 1
    assert persistent.aiocqhttp_enabled_count == 1
    assert persistent.status is PersistentConfigurationStatus.READY
    assert runtime.runtime_platform_count == 0
    assert runtime.status is RuntimePlatformStatus.RUNTIME_NOT_STARTED


def test_absent_platform_is_a_persistent_configuration_failure() -> None:
    """Classify no configured platform without consulting runtime state."""

    result = PersistentConfigurationReadiness.from_mapping({"platform": []})

    assert result.status is PersistentConfigurationStatus.PLATFORM_CONFIGURATION_MISSING


def test_disabled_aiocqhttp_is_not_a_missing_runtime() -> None:
    """Classify a configured but disabled aiocqhttp platform accurately."""

    result = PersistentConfigurationReadiness.from_mapping(
        {"platform": [{"type": "aiocqhttp", "enable": False}]}
    )

    assert result.configured_platform_count == 1
    assert result.aiocqhttp_enabled_count == 0
    assert result.status is PersistentConfigurationStatus.PLATFORM_DISABLED


@pytest.mark.parametrize(
    ("created", "listener", "connected", "expected"),
    [
        (
            False,
            False,
            False,
            RuntimePlatformStatus.RUNTIME_PLATFORM_INSTANCE_NOT_CREATED,
        ),
        (True, False, False, RuntimePlatformStatus.LISTENER_NOT_READY),
        (True, True, False, RuntimePlatformStatus.EXTERNAL_ONEBOT_NOT_CONNECTED),
        (True, True, True, RuntimePlatformStatus.READY),
    ],
)
def test_runtime_readiness_classifies_only_initialized_runtime_state(
    created: bool,
    listener: bool,
    connected: bool,
    expected: RuntimePlatformStatus,
) -> None:
    """Map initialized runtime observations without reinterpreting config."""

    result = RuntimePlatformReadiness.from_observation(
        runtime_initialized=True,
        runtime_platform_count=1 if created else 0,
        aiocqhttp_instance_created=created,
        listener_6199_ready=listener,
        onebot_connected=connected,
    )

    assert result.status is expected


def test_runtime_manager_is_never_read_before_initialization() -> None:
    """Avoid treating uninitialized manager state as configuration evidence."""

    class FailingManager:
        """Fail if a runtime-only source is read before it is initialized."""

        def get_insts(self) -> list[object]:
            """Reject an invalid runtime-state read."""

            raise AssertionError("must not read before initialization")

    result = RuntimePlatformReadiness.from_platform_manager(
        FailingManager(),
        runtime_initialized=False,
        listener_6199_ready=False,
        onebot_connected=False,
    )

    assert result.status is RuntimePlatformStatus.RUNTIME_NOT_STARTED


def test_runtime_manager_reads_only_initialized_platforms() -> None:
    """Use instantiated aiocqhttp objects only for runtime readiness."""

    class Platform:
        """Offline aiocqhttp platform shape without network behavior."""

        def meta(self) -> object:
            """Return minimal platform metadata."""

            return type("Meta", (), {"name": "aiocqhttp"})()

    class Manager:
        """Offline PlatformManager shape exposing one constructed platform."""

        def get_insts(self) -> list[Platform]:
            """Return the one in-memory fake platform."""

            return [Platform()]

    result = RuntimePlatformReadiness.from_platform_manager(
        Manager(),
        runtime_initialized=True,
        listener_6199_ready=True,
        onebot_connected=False,
    )

    assert result.runtime_platform_count == 1
    assert result.aiocqhttp_instance_created
    assert result.status is RuntimePlatformStatus.EXTERNAL_ONEBOT_NOT_CONNECTED


def test_persistent_readiness_uses_read_only_production_loader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Use the AstrBotConfig read-only entry without returning private fields."""

    secret = "private-value-must-not-appear"
    calls: list[str] = []

    def load_read_only(path: str) -> dict:
        """Return a fake private configuration for an isolated loader seam."""

        calls.append(path)
        return {"platform": [{"type": "aiocqhttp", "enable": True, "token": secret}]}

    monkeypatch.setattr(AstrBotConfig, "load_read_only", load_read_only)
    result = PersistentConfigurationReadiness.from_production_config(
        tmp_path / "cmd_config.json"
    )

    assert calls == [str(tmp_path / "cmd_config.json")]
    assert result.status is PersistentConfigurationStatus.READY
    assert secret not in repr(result)
