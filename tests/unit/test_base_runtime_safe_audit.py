"""Tests for the redacted Base Runtime platform readiness contract."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _load_audit_module():
    """Load the standalone safe audit without starting AstrBot.

    Returns:
        The loaded safe-audit module.
    """
    script = Path(__file__).parents[2] / "scripts" / "base_runtime_safe_audit.py"
    specification = importlib.util.spec_from_file_location(
        "base_runtime_safe_audit", script
    )
    assert specification is not None
    assert specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def _write_config(path: Path, platforms: list[dict]) -> None:
    """Write a test-only private-config shape without sensitive values.

    Args:
        path: Isolated test configuration path.
        platforms: Minimal platform entries with no credentials or targets.
    """
    path.write_text(json.dumps({"platform": platforms}), encoding="utf-8")


def test_zero_platforms_fail_closed_without_listener_wait(tmp_path: Path) -> None:
    """Classify an empty platform list as configuration missing."""
    audit = _load_audit_module()
    config = tmp_path / "cmd_config.json"
    _write_config(config, [])

    status, enabled, configured, enabled_count, host_valid = (
        audit._safe_platform_status(config)
    )

    assert (status, enabled, configured, enabled_count, host_valid) == (
        "NO_ENABLED_PLATFORM",
        False,
        0,
        0,
        False,
    )
    assert (
        audit._readiness_result(status) == "BASE_RUNTIME_PLATFORM_CONFIGURATION_MISSING"
    )


def test_disabled_aiocqhttp_fails_closed_without_listener_wait(tmp_path: Path) -> None:
    """Classify a disabled aiocqhttp entry without exposing its settings."""
    audit = _load_audit_module()
    config = tmp_path / "cmd_config.json"
    _write_config(config, [{"type": "aiocqhttp", "enable": False}])

    status, enabled, configured, enabled_count, host_valid = (
        audit._safe_platform_status(config)
    )

    assert (status, enabled, configured, enabled_count, host_valid) == (
        "PLATFORM_DISABLED",
        False,
        1,
        0,
        False,
    )
    assert audit._readiness_result(status) == "BASE_RUNTIME_PLATFORM_DISABLED"


def test_one_enabled_aiocqhttp_is_ready_to_wait_for_listener(tmp_path: Path) -> None:
    """Allow listener waiting only after the exact platform contract is valid."""
    audit = _load_audit_module()
    config = tmp_path / "cmd_config.json"
    _write_config(
        config,
        [
            {
                "type": "aiocqhttp",
                "enable": True,
                "ws_reverse_host": "localhost",
                "ws_reverse_port": 6199,
            }
        ],
    )

    status, enabled, configured, enabled_count, host_valid = (
        audit._safe_platform_status(config)
    )

    assert (status, enabled, configured, enabled_count, host_valid) == (
        "VALID",
        True,
        1,
        1,
        True,
    )
    assert (
        audit._readiness_result(status) == "BASE_RUNTIME_PLATFORM_CONFIGURATION_READY"
    )


def test_invalid_platform_shape_never_exposes_private_values(tmp_path: Path) -> None:
    """Fail closed for malformed platform configuration without echoing input."""
    audit = _load_audit_module()
    config = tmp_path / "cmd_config.json"
    secret = "token=private-value"
    config.write_text(json.dumps({"platform": [{"enable": secret}]}), encoding="utf-8")

    status, *_ = audit._safe_platform_status(config)

    assert status == "NO_ENABLED_PLATFORM"
    assert secret not in audit._readiness_result(status)
