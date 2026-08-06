"""SID-verified local storage for the Gate 3D File Transport."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SecureDirectoryResult:
    """Redacted result of creating and verifying one secure runtime directory.

    Args:
        ready: Whether the directory passed final SID-based verification.
        stage: Safe creation or verification stage.
        reason: Safe failure reason, if any.
        owner_sid_matches: Whether the owner matches the current process user.
        current_user_write: Whether the current process user has full control.
        unsafe_write_sid_count: Number of non-allowlisted write ACEs.
    """

    ready: bool
    stage: str
    reason: str | None
    owner_sid_matches: bool
    current_user_write: bool
    unsafe_write_sid_count: int


class SecureRuntimeDirectoryError(RuntimeError):
    """Raised when production runtime storage cannot be resolved safely."""


def resolve_gate3d_runtime_directory(
    test_directory: Path | None = None,
) -> Path:
    """Resolve the sole Gate 3D runtime directory without repository coupling.

    Args:
        test_directory: Explicit isolated directory allowed only for tests.

    Returns:
        The injected test directory or the fixed user-local production directory.

    Raises:
        SecureRuntimeDirectoryError: If production Windows storage is unavailable.
    """

    if test_directory is not None:
        return Path(test_directory)
    if os.name != "nt":
        raise SecureRuntimeDirectoryError("WINDOWS_RUNTIME_DIRECTORY_REQUIRED")
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app_data:
        raise SecureRuntimeDirectoryError("LOCALAPPDATA_MISSING")
    try:
        return Path(local_app_data) / "AstrBotCore" / "gate3d"
    except (TypeError, ValueError) as exc:
        raise SecureRuntimeDirectoryError("LOCALAPPDATA_INVALID") from exc


_WINDOWS_SECURE_DIRECTORY_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
function Emit([bool]$ready, [string]$stage, [string]$reason, [bool]$owner, [bool]$write, [int]$unsafe) {
  [pscustomobject]@{ ready=$ready; stage=$stage; reason=$reason; owner_sid_matches=$owner; current_user_write=$write; unsafe_write_sid_count=$unsafe } | ConvertTo-Json -Compress
}
try {
  $path = [Environment]::GetEnvironmentVariable('ASTRBOT_GATE3D_RUNTIME_DIRECTORY', 'Process')
  if ([string]::IsNullOrWhiteSpace($path)) { throw 'runtime directory missing' }
  [void][System.IO.Directory]::CreateDirectory($path)
  $current = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
  $system = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-18')
  $admins = [System.Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
  $allowed = @($current, $system, $admins)
  $security = [System.Security.AccessControl.DirectorySecurity]::new()
  $security.SetAccessRuleProtection($true, $false)
  foreach ($sid in $allowed) {
    $rule = [System.Security.AccessControl.FileSystemAccessRule]::new($sid, [System.Security.AccessControl.FileSystemRights]::FullControl, [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit', [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)
    [void]$security.AddAccessRule($rule)
  }
  $security.SetOwner($current)
  [System.IO.Directory]::SetAccessControl($path, $security)
  $directory = [System.IO.DirectoryInfo]::new($path)
  $verified = $directory.GetAccessControl([System.Security.AccessControl.AccessControlSections]::Access -bor [System.Security.AccessControl.AccessControlSections]::Owner)
  $owner = $verified.GetOwner([System.Security.Principal.SecurityIdentifier]).Value -eq $current.Value
  $rules = @($verified.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))
  $full = [System.Security.AccessControl.FileSystemRights]::FullControl
  $currentWrite = @($rules | Where-Object { $_.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Allow -and $_.IdentityReference.Value -eq $current.Value -and (($_.FileSystemRights -band $full) -ne 0) }).Count -gt 0
  $unsafe = @($rules | Where-Object {
    $isAllowed = $false
    foreach ($sid in $allowed) { if ($_.IdentityReference.Value -eq $sid.Value) { $isAllowed = $true; break } }
    $_.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Allow -and -not $isAllowed -and (($_.FileSystemRights -band $full) -ne 0)
  }).Count
  if ($owner -and $currentWrite -and $unsafe -eq 0) { Emit $true 'VERIFY_DACL' $null $owner $currentWrite $unsafe } else { Emit $false 'VERIFY_DACL' 'DACL_VERIFICATION_FAILED' $owner $currentWrite $unsafe }
}
catch { Emit $false 'WINDOWS_SECURITY_API' 'WINDOWS_SECURITY_API_FAILED' $false $false 0 }
"""


class WindowsSecureRuntimeDirectory:
    """Create and verify a SID-only DACL without localized identity names."""

    def __init__(
        self,
        directory: Path,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.directory = directory
        self._runner = runner

    def ensure(self) -> SecureDirectoryResult:
        """Set then re-read the DACL using Windows security objects.

        Returns:
            A redacted result. Any unavailable API or invalid result is closed.
        """

        if os.name != "nt":
            return SecureDirectoryResult(
                False, "WINDOWS_SECURITY_API", "WINDOWS_REQUIRED", False, False, 0
            )
        environment = os.environ.copy()
        environment["ASTRBOT_GATE3D_RUNTIME_DIRECTORY"] = str(self.directory)
        try:
            completed = self._runner(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    _WINDOWS_SECURE_DIRECTORY_SCRIPT,
                ],
                capture_output=True,
                check=False,
                env=environment,
                text=True,
                timeout=5,
            )
            payload = json.loads(completed.stdout.strip().splitlines()[-1])
            result = SecureDirectoryResult(
                bool(payload["ready"]),
                str(payload["stage"]),
                str(payload["reason"]) if payload["reason"] else None,
                bool(payload["owner_sid_matches"]),
                bool(payload["current_user_write"]),
                int(payload["unsafe_write_sid_count"]),
            )
        except (
            IndexError,
            KeyError,
            OSError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
            subprocess.TimeoutExpired,
        ):
            return SecureDirectoryResult(
                False,
                "WINDOWS_SECURITY_API",
                "WINDOWS_SECURITY_API_FAILED",
                False,
                False,
                0,
            )
        if completed.returncode != 0:
            return SecureDirectoryResult(
                False,
                "WINDOWS_SECURITY_API",
                "WINDOWS_SECURITY_API_FAILED",
                result.owner_sid_matches,
                result.current_user_write,
                result.unsafe_write_sid_count,
            )
        return result


class PosixSecureRuntimeDirectory:
    """Fail closed outside Windows because Gate 3D production is Windows-only."""

    def __init__(self, _directory: Path) -> None:
        pass

    def ensure(self) -> SecureDirectoryResult:
        """Return a safe unsupported-platform result."""

        return SecureDirectoryResult(
            False, "WINDOWS_SECURITY_API", "WINDOWS_REQUIRED", False, False, 0
        )
