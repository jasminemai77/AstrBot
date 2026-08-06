"""Focused tests for SID-verified Gate 3D runtime storage."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from astrbot.core.agent.secure_runtime_directory import (
    SecureDirectoryResult,
    SecureRuntimeDirectoryError,
    WindowsSecureRuntimeDirectory,
    resolve_gate3d_runtime_directory,
)


def test_runtime_directory_uses_localappdata_not_repository_or_cwd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Production resolution is fixed beneath LOCALAPPDATA."""

    local_app_data = tmp_path / "user-local"
    other_cwd = tmp_path / "other-cwd"
    other_cwd.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(local_app_data))
    monkeypatch.chdir(other_cwd)

    assert (
        resolve_gate3d_runtime_directory() == local_app_data / "AstrBotCore" / "gate3d"
    )


def test_runtime_directory_fails_closed_without_localappdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing production user-local root cannot fall back to the repository."""

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(SecureRuntimeDirectoryError):
        resolve_gate3d_runtime_directory()
    assert (
        resolve_gate3d_runtime_directory(tmp_path / "injected") == tmp_path / "injected"
    )


def test_windows_secure_directory_requires_sid_verified_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful command is insufficient when final DACL verification fails."""

    monkeypatch.setattr("astrbot.core.agent.secure_runtime_directory.os.name", "nt")

    def runner(*_args, **_kwargs):
        return subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {
                    "ready": False,
                    "stage": "VERIFY_DACL",
                    "reason": "DACL_VERIFICATION_FAILED",
                    "owner_sid_matches": True,
                    "current_user_write": True,
                    "unsafe_write_sid_count": 1,
                }
            ),
            "",
        )

    result = WindowsSecureRuntimeDirectory(tmp_path / "secure", runner).ensure()

    assert result == SecureDirectoryResult(
        False, "VERIFY_DACL", "DACL_VERIFICATION_FAILED", True, True, 1
    )


def test_windows_secure_directory_accepts_only_verified_safe_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backend consumes only redacted SID-verification fields."""

    monkeypatch.setattr("astrbot.core.agent.secure_runtime_directory.os.name", "nt")

    def runner(*_args, **_kwargs):
        return subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {
                    "ready": True,
                    "stage": "VERIFY_DACL",
                    "reason": None,
                    "owner_sid_matches": True,
                    "current_user_write": True,
                    "unsafe_write_sid_count": 0,
                }
            ),
            "",
        )

    result = WindowsSecureRuntimeDirectory(tmp_path / "secure", runner).ensure()

    assert result.ready is True
    assert result.owner_sid_matches is True
    assert result.current_user_write is True
    assert result.unsafe_write_sid_count == 0
