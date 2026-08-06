"""Run a redacted, offline audit for the base AstrBot runtime.

This script intentionally uses only the standard library. It does not import
AstrBot, start a listener owned by AstrBot, or expose private configuration.
"""

from __future__ import annotations

import errno
import importlib.util
import json
import os
import socket
import sqlite3
import sys
from pathlib import Path
from typing import Any


def _bool(value: bool) -> str:
    """Return a stable lower-case boolean string.

    Args:
        value: Value to render.

    Returns:
        The stable audit representation.
    """
    return "true" if value else "false"


def _safe_platform_status(
    config_path: Path,
) -> tuple[str, bool | None, int | None, int | None, bool]:
    """Classify platform configuration without returning any configuration value.

    Args:
        config_path: Private configuration file to inspect.

    Returns:
        The configuration status, aiocqhttp enabled status, configured-platform
        count, enabled-platform count, and host-shape validity.
    """
    if not config_path.is_file():
        return "CONFIG_NOT_FOUND", None, None, None, False
    try:
        with config_path.open("r", encoding="utf-8-sig") as config_file:
            config = json.load(config_file)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return "INVALID", None, None, None, False
    if not isinstance(config, dict):
        return "INVALID", None, None, None, False
    platforms = config.get("platform")
    if not isinstance(platforms, list):
        return "INVALID", None, None, None, False
    enabled_count = sum(
        isinstance(item, dict) and item.get("enable") is True for item in platforms
    )
    aiocqhttp = [
        item
        for item in platforms
        if isinstance(item, dict) and item.get("type") == "aiocqhttp"
    ]
    if not aiocqhttp:
        return "NO_ENABLED_PLATFORM", False, len(platforms), enabled_count, False
    if any(not isinstance(item.get("enable"), bool) for item in aiocqhttp):
        return "INVALID", None, len(platforms), enabled_count, False
    enabled = [item for item in aiocqhttp if item["enable"]]
    if not enabled:
        return "PLATFORM_DISABLED", False, len(platforms), enabled_count, False
    if len(enabled) != 1:
        return "INVALID", True, len(platforms), enabled_count, False
    platform = enabled[0]
    host = platform.get("ws_reverse_host")
    port = platform.get("ws_reverse_port")
    host_valid = isinstance(host, str) and bool(host.strip())
    port_valid = isinstance(port, int) and not isinstance(port, bool) and port == 6199
    return (
        ("VALID" if host_valid and port_valid else "INVALID"),
        True,
        len(platforms),
        enabled_count,
        host_valid,
    )


def _readiness_result(platform_status: str) -> str:
    """Map a safe platform classification to the preflight contract result.

    Args:
        platform_status: The sanitized result from ``_safe_platform_status``.

    Returns:
        The fixed Base Runtime readiness result.
    """
    return {
        "NO_ENABLED_PLATFORM": "BASE_RUNTIME_PLATFORM_CONFIGURATION_MISSING",
        "PLATFORM_DISABLED": "BASE_RUNTIME_PLATFORM_DISABLED",
        "VALID": "BASE_RUNTIME_PLATFORM_CONFIGURATION_READY",
    }.get(platform_status, "BASE_RUNTIME_PLATFORM_CONFIGURATION_INVALID")


def _port_6199_bind_test() -> tuple[bool, str]:
    """Bind, listen, and immediately close the local test socket.

    Returns:
        Whether the check passed and a fixed failure class.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 6199))
        sock.listen(1)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048:
            return False, "PORT_IN_USE"
        if exc.errno == errno.EACCES or getattr(exc, "winerror", None) == 10013:
            return False, "ACCESS_DENIED"
        if exc.errno == errno.EADDRNOTAVAIL:
            return False, "INVALID_ADDRESS"
        return False, "SOCKET_ERROR_SANITIZED"
    finally:
        sock.close()
    return True, "NONE"


def _database_openable(database_path: Path) -> bool:
    """Perform a read-only database open check without creating any database.

    Args:
        database_path: Existing SQLite database path.

    Returns:
        Whether the existing database accepted a read-only query.
    """
    if not database_path.is_file():
        return False
    try:
        connection = sqlite3.connect(
            f"file:{database_path.resolve().as_posix()}?mode=ro",
            uri=True,
            timeout=2,
        )
        try:
            connection.execute("SELECT 1")
        finally:
            connection.close()
    except sqlite3.Error:
        return False
    return True


def main() -> int:
    """Print the fixed, redacted base-runtime audit result.

    Returns:
        Process exit status. The audit result is communicated through fixed
        output fields so callers do not need exception details.
    """
    root = Path.cwd()
    data_dir = root / "data"
    config_path = data_dir / "cmd_config.json"
    expected_venv_python = root / ".venv" / "Scripts" / "python.exe"
    dependency_modules = ("astrbot", "aiocqhttp", "aiosqlite", "sqlalchemy", "sqlmodel")
    dependencies_present = all(
        importlib.util.find_spec(module) is not None for module in dependency_modules
    )
    config_status, enabled, platform_count, enabled_count, host_valid = (
        _safe_platform_status(config_path)
    )
    bind_pass, bind_failure = _port_6199_bind_test()

    fields: dict[str, Any] = {
        "python_executable_valid": Path(sys.executable).resolve()
        == expected_venv_python.resolve(),
        "venv_imports_valid": dependencies_present,
        "required_dependencies_present": dependencies_present,
        "working_directory_valid": (root / "main.py").is_file(),
        "data_directory_readable": data_dir.is_dir() and os.access(data_dir, os.R_OK),
        "data_directory_writable": data_dir.is_dir() and os.access(data_dir, os.W_OK),
        "database_openable": _database_openable(data_dir / "data_v4.db"),
        "base_config_parseable": config_status not in {"CONFIG_NOT_FOUND", "INVALID"},
        "aiocqhttp_platform_config_present": config_status
        not in {"NO_ENABLED_PLATFORM", "CONFIG_NOT_FOUND", "INVALID"},
        "aiocqhttp_platform_enabled": enabled,
        "configured_platform_count": platform_count,
        "enabled_platform_count": enabled_count,
        "port_6199_available": bind_pass,
        "port_6199_bind_test_pass": bind_pass,
        "listener_host_valid": host_valid,
        "platform_configuration_status": config_status,
        "failure_class": bind_failure,
        "onebot_transport_role": "SERVER",
        "expected_listener_owner": "ASTRBOT",
        "readiness_result": _readiness_result(config_status),
    }
    for name, value in fields.items():
        if isinstance(value, bool):
            print(f"{name}={_bool(value)}")
        elif value is None:
            print(f"{name}=UNKNOWN")
        else:
            print(f"{name}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
